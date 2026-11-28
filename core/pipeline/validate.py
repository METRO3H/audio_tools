"""
core/pipeline/validate.py
-------------------------
Dos niveles de validación de una plantilla ya parseada (ver model.parse_template):

    static_issues(template)          sin disco: conexiones, tipos, cantidades, formatos, parámetros
                                     (con el mismo `*Options.from_dict` que usa cada tool) y choques
                                     de carpetas de salida entre pasos.
    preview(template, base, ...)     con los archivos reales de las fuentes: qué toma cada fuente,
                                     cuántos archivos llegan a cada paso (siguiendo las keys) y qué
                                     queda sin pareja. Los pasos que solo dependen de fuentes se
                                     planifican de verdad (plan_X), así sus errores salen antes.

Los archivos intermedios no existen hasta ejecutar: el plan real de esos pasos se pide justo antes
de cada uno (runner.py). Es una limitación consciente.

Cada problema: {"level": "error" | "warning", "step"?: id, "source"?: id, "port"?: nombre, "message"}.
Con algún "error" no se puede ejecutar.
"""

from __future__ import annotations

from pathlib import Path

from core.models import (
    AudioToVideoOptions,
    EmbedSubtitlesOptions,
    FilenamesOptions,
    OptimizeImageOptions,
    TranscribeOptions,
    TranslateOptions,
)
from core.pipeline.model import Template, parse_ref
from core.pipeline import renames
from core.pipeline.registry import FIRST_ONLY_TOOLS, TOOLS, Artifact, Context, join_keys
from core.pipeline.sources import apply_override, parse_folders, resolve_source

_OPTIONS = {
    "optimize_image": OptimizeImageOptions,
    "audio_to_video": AudioToVideoOptions,
    "transcribe": TranscribeOptions,
    "translate": TranslateOptions,
    "embed_subtitles": EmbedSubtitlesOptions,
}


class _FilenamesCheck:
    """FilenamesOptions con una fila de ejemplo: sin disco no hay archivos que pasarle."""

    @staticmethod
    def from_dict(options: dict):
        return FilenamesOptions.from_dict({**options, "files": options.get("files") or [{"path": "C:/pipeline/x.mp3"}]})


_OPTIONS["translate_filenames"] = _FilenamesCheck

_PLACEHOLDER_EXT = {"audio": ".mp3", "video": ".mp4", "image": ".png", "subtitle": ".srt"}


def _issue(level: str, message: str, **where) -> dict:
    return {"level": level, **{k: v for k, v in where.items() if v is not None}, "message": message}


def _producer_kind(template: Template, ref: str) -> tuple[str | None, dict]:
    """(tipo, attrs) de lo que entrega una conexión."""
    kind, ident = parse_ref(ref)
    if kind == "source":
        src = template.source(ident)
        return (src.kind if src else None), {}
    step = template.step(ident)
    if step is None:
        return None, {}
    desc = TOOLS[step.tool]
    return desc.output.kind, desc.output_attrs(step.params)


def _single(template: Template, ref: str) -> bool:
    """¿La conexión entrega como mucho UN archivo? (para entradas que solo aceptan uno)."""
    kind, ident = parse_ref(ref)
    if kind == "source":
        src = template.source(ident)
        return src is not None and src.rule == "images"
    step = template.step(ident)
    if step is None:
        return False
    desc = TOOLS[step.tool]
    primary_ref = step.inputs.get(desc.primary)
    return primary_ref is not None and _single(template, primary_ref)


def optional_only(template: Template, step_id: str) -> bool:
    """
    ¿La salida de este paso solo alimenta entradas OPCIONALES (p. ej. la imagen de Audio→Video)?
    Entonces, si el paso no recibe nada, se omite sin que sea un error (el video va con fondo negro).
    """
    consumers = [
        (s, port) for s in template.steps for port, ref in s.inputs.items() if ref == f"step:{step_id}"
    ]
    return bool(consumers) and all(
        not next(p for p in TOOLS[s.tool].ports_for(s.params) if p.name == port).required for s, port in consumers
    )


def static_issues(template: Template) -> list[dict]:
    issues: list[dict] = []
    output_dirs: dict[str, str] = {}

    for index, step in enumerate(template.steps):
        desc = TOOLS[step.tool]
        name = step.label or desc.label

        if step.tool in FIRST_ONLY_TOOLS and index != 0:
            issues.append(_issue(
                "error",
                f"«{name}» tiene que ser el primer paso: renombra los archivos de las fuentes antes "
                "de que los use cualquier otro.",
                step=step.id,
            ))

        for port in desc.ports_for(step.params):
            ref = step.inputs.get(port.name)
            if ref is None:
                if port.required:
                    issues.append(_issue("error", f"«{name}»: falta conectar «{port.label}».", step=step.id, port=port.name))
                continue
            kind, attrs = _producer_kind(template, ref)
            if kind != port.kind:
                issues.append(_issue(
                    "error",
                    f"«{name}»: «{port.label}» espera {port.kind} y la conexión entrega {kind}.",
                    step=step.id, port=port.name,
                ))
                continue
            fmt = attrs.get("format")
            if port.formats and fmt and fmt not in port.formats:
                issues.append(_issue(
                    "error",
                    f"«{name}»: «{port.label}» solo acepta {', '.join('.' + f for f in port.formats)} "
                    f"y el paso anterior produce .{fmt}. Cambia el formato de salida de ese paso.",
                    step=step.id, port=port.name,
                ))
            if not port.many and not _single(template, ref):
                issues.append(_issue(
                    "warning",
                    f"«{name}»: «{port.label}» acepta un solo archivo; si la conexión trae varios, el paso fallará.",
                    step=step.id, port=port.name,
                ))

        problems = desc.static_check(step.params)
        for message in problems:
            issues.append(_issue("error", f"«{name}»: {message}", step=step.id))
        if not problems:
            placeholders = {
                p.name: [Artifact(f"C:/pipeline/placeholder{_PLACEHOLDER_EXT[p.kind]}", p.kind, "placeholder")]
                for p in desc.inputs
                if p.name in step.inputs
            }
            try:
                options = desc.build(placeholders, step.params, Context(base_folder="C:/pipeline"))
                _OPTIONS[step.tool].from_dict(options)
            except ValueError as exc:
                issues.append(_issue("error", f"«{name}»: {exc}", step=step.id))

        out_dir = desc.output_dir(step.params)
        if out_dir:
            other = output_dirs.get(out_dir)
            if other is not None:
                issues.append(_issue(
                    "error",
                    f"«{name}» y «{other}» escriben en la misma carpeta (./{out_dir}): "
                    "cambia la subcarpeta de salida de uno de los dos.",
                    step=step.id,
                ))
            else:
                output_dirs[out_dir] = name

    used = {parse_ref(ref)[1] for s in template.steps for ref in s.inputs.values() if ref.startswith("source:")}
    for src in template.sources:
        if src.id not in used:
            issues.append(_issue("warning", f"La fuente «{src.label}» no la usa ningún paso.", source=src.id))
    return issues


def accepted(artifacts: list[Artifact], port) -> list[Artifact]:
    """Los artefactos que un puerto acepta (p. ej. Translate solo toma .srt)."""
    if not port.formats:
        return list(artifacts)
    return [a for a in artifacts if a.attrs.get("format", Path(a.path).suffix.lower().lstrip(".")) in port.formats]


def preview(template: Template, base_folder: str, overrides: dict | None = None, host=None,
            folders: dict | None = None) -> dict:
    """
    La vista previa de una ejecución. `overrides`: {source_id: [rutas]} (la selección manual);
    `folders`: {source_id: carpeta relativa} (la carpeta elegida a mano, en lugar de la regla).
    `host` (opcional): con él se planifican de verdad los pasos que solo dependen de fuentes.
    """
    issues = static_issues(template)
    base = Path(base_folder) if base_folder else None
    if base is None or not base.is_dir():
        issues.append(_issue("error", f"La carpeta base no existe: {base_folder}"))
        return {"sources": {}, "steps": {}, "issues": issues}

    overrides = overrides or {}
    try:
        folders = parse_folders(folders, template.sources)
    except ValueError as exc:
        issues.append(_issue("error", str(exc)))
        folders = {}
    used = {parse_ref(ref)[1] for s in template.steps for ref in s.inputs.values() if ref.startswith("source:")}
    resolved = {}
    for src in template.sources:
        r = resolve_source(src, base, folders.get(src.id))
        try:
            r = apply_override(r, overrides.get(src.id))
        except ValueError as exc:
            issues.append(_issue("error", str(exc), source=src.id))
        resolved[src.id] = r
        if r.error and src.id in used:
            issues.append(_issue("warning", f"Fuente «{src.label}»: {r.error}.", source=src.id))

    keys: dict[str, list[Artifact]] = {f"source:{sid}": r.artifacts for sid, r in resolved.items()}
    steps_out: dict[str, dict] = {}
    for step in template.steps:
        desc = TOOLS[step.tool]
        name = step.label or desc.label
        ports = desc.ports_for(step.params)
        inputs = {p.name: accepted(keys.get(step.inputs.get(p.name, ""), []), p) for p in ports}
        matched, unmatched = join_keys(desc, inputs)
        primary = [a for a in inputs.get(desc.primary, []) if a.key in matched]
        info = {
            "inputs": {port: len(arts) for port, arts in inputs.items()},
            "outputs": len(primary),
            "unmatched": sorted(unmatched),
            "will_skip": None,
            "empty": False,
        }
        if unmatched:
            issues.append(_issue(
                "warning",
                f"«{name}»: {len(unmatched)} archivo(s) sin pareja quedarán fuera: " + ", ".join(sorted(unmatched)[:5])
                + ("…" if len(unmatched) > 5 else ""),
                step=step.id,
            ))
        empty = [
            p for p in ports
            if p.required and p.name in step.inputs and not inputs[p.name]
        ]
        # ¿Las entradas que quedaron vacías vienen de un paso que ya estaba vacío?
        upstream_empty = bool(empty) and all(
            step.inputs[p.name].startswith("step:") and steps_out.get(step.inputs[p.name][5:], {}).get("empty")
            for p in empty
        )
        if empty:
            info["empty"] = True
            if upstream_empty:
                pass  # consecuencia de un paso anterior vacío: ya se avisó allí
            elif optional_only(template, step.id):
                issues.append(_issue(
                    "warning", f"«{name}» no recibe archivos y se omitirá (su salida es opcional).", step=step.id,
                ))
            else:
                issues.append(_issue(
                    "error", f"«{name}»: «{empty[0].label}» no recibe ningún archivo.", step=step.id, port=empty[0].name,
                ))

        from_sources_only = all(ref.startswith("source:") for ref in step.inputs.values())
        if host is not None and from_sources_only and primary and not desc.static_check(step.params):
            try:
                options = desc.build(inputs, step.params, Context(base_folder=str(base), host=host))
                plan = host.plan(step.tool, options)
            except ValueError as exc:
                plan = {"error": str(exc)}
            if "error" in plan:
                issues.append(_issue("error", f"«{name}»: {plan['error']}", step=step.id))
            else:
                items = desc.plan_items(plan)
                info["will_skip"] = (
                    sum(1 for it in items if desc.is_complete(it, host)) if step.on_existing == "skip" else 0
                )

        if step.tool == "translate_filenames":
            gs = renames.groups(renames.source_paths({sid: {"artifacts": [a.to_dict() for a in r.artifacts]}
                                                      for sid, r in resolved.items()}))
            info["outputs"] = sum(len(g["paths"]) for g in gs)
            detect = getattr(host, "detect_language", None)
            info["to_translate"] = len(renames.translation_entries(gs, detect)) if detect else None

        out = [Artifact(a.path, desc.output.kind, a.key, desc.output_attrs(step.params)) for a in primary]
        keys[f"step:{step.id}"] = out
        steps_out[step.id] = info

    return {
        "sources": {sid: r.to_dict() for sid, r in resolved.items()},
        "steps": steps_out,
        "issues": issues,
    }


def has_errors(issues: list[dict]) -> bool:
    return any(i["level"] == "error" for i in issues)
