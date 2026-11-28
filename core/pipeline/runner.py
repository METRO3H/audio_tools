"""
core/pipeline/runner.py
-----------------------
Ejecuta una plantilla sobre una carpeta base, paso a paso y en orden, usando la API pública de cada
tool a través de un `host`:

    host.plan(tool_id, options) -> dict            el plan_X de la tool ({"error"} si no vale)
    host.run(tool_id, options) -> None             el run_X (avisa por eventos con job_id)
    host.cancel_tools() -> None                    cancela el job en curso
    host.observe(fn) -> remove                     fn(event, detail) por cada evento de las tools
    host.duration(path) -> float                   ffprobe
    host.has_subtitles(path) -> bool               ffprobe: ¿tiene alguna pista de subtítulos?
    host.translation_assets(lang, kind="srt") -> (prompt, glossary)
    host.apply_renames(pairs) -> dict              api.apply_filename_renames ({renamed, errors})
    host.best_encoder() -> str
    host.remote_target(kind) -> dict               {"mode": "remote", host, port}; ValueError si no hay
    host.emit(event, detail) -> None               eventos del pipeline al frontend
    host.alert() -> None                           aviso al usuario (parpadeo + sonido)

Por cada paso: junta sus entradas (fuentes o salidas de pasos anteriores) → arma las opciones →
plan_X → omite lo que ya está hecho y completo (si el paso lo pide) → run_X → espera su `done` →
comprueba en disco cada salida prevista. A los pasos siguientes solo pasan los archivos que salieron
bien (o que ya estaban). Un paso que falla bloquea a los que dependen de él; los independientes
siguen. Todo el estado se guarda tras cada cambio (store) y se emite como
`audiotools:pipeline:run`, así se puede reanudar y la UI puede reconectarse.

«Traducir nombres» (si está, es el primer paso) es distinto: traduce los nombres de los archivos y
carpetas de la carpeta base (menos las carpetas de las fuentes), los renombra en su lugar y cambia las rutas de las fuentes de la ejecución, así los
pasos siguientes ya trabajan con los nombres nuevos. Con «pedir confirmación» se queda en `awaiting`
(con la propuesta en `approval`) hasta que llegue `approve()`. Si falla, no corre nada más: seguir
con los nombres viejos dejaría salidas con nombres que la próxima ejecución ya no reconoce.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from core.jobs import describe_error
from core.pipeline import renames
from core.pipeline.model import Template, parse_ref
from core.pipeline.registry import TOOLS, Artifact, Context, PlanItem, join_keys
from core.pipeline.sources import apply_override, parse_folders, resolve_source
from core.pipeline.model import parse_template
from core.pipeline.registry import REMOTE_TOOLS, TOOL_PORTS
from core.pipeline.validate import accepted, optional_only

EVENT_RUN = "audiotools:pipeline:run"
EVENT_ALERT = "audiotools:pipeline:alert"

# Estados de un paso.
PENDING, RUNNING, OK, WARNING, PARTIAL, SKIPPED, FAILED, BLOCKED, CANCELLED = (
    "pending", "running", "ok", "warning", "partial", "skipped", "failed", "blocked", "cancelled",
)
AWAITING = "awaiting"   # «Traducir nombres» esperando que el usuario confirme los nombres
_DONE_OK = (OK, WARNING, PARTIAL, SKIPPED)   # entregan salidas a los pasos siguientes

# Estados de un archivo dentro de un paso.
ITEM_PENDING, ITEM_OK, ITEM_EXISTED, ITEM_FAILED = "pending", "ok", "existed", "failed"

# Tras pedir cancelar, cuánto se espera el `done` del job antes de darlo por cancelado igual.
CANCEL_GRACE_SECONDS = 30.0


def new_run_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


def _now() -> float:
    return time.time()


EVENT_PREVIEW_READY = "audiotools:translation:preview_ready"


@dataclass
class _Waiter:
    job_id: str
    event: threading.Event
    detail: dict | None = None
    preview: list | None = None   # los nombres traducidos (preview_ready de la tool de nombres)


@dataclass
class _Approval:
    step_id: str
    event: threading.Event
    decisions: list | None = None


class PipelineRunner:
    """Un pipeline a la vez. `start` y `resume` arrancan un hilo y retornan de inmediato."""

    def __init__(self, host, store):
        self._host = host
        self._store = store
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._run: dict | None = None
        self._waiter: _Waiter | None = None
        self._approval: _Approval | None = None
        self._template = None

    # ── Estado público ─────────────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> dict | None:
        with self._lock:
            return _copy(self._run) if self._run else None

    # ── Arranque ───────────────────────────────────────────────────────────────

    def start(self, template: Template, base_folder: str, run_params: dict, overrides: dict, run_id: str,
              folders: dict | None = None) -> dict:
        """
        Prepara la ejecución (fuentes resueltas) y arranca el hilo. Devuelve el estado inicial.
        `folders`: {source_id: carpeta relativa} elegida a mano en lugar de la de la regla.
        """
        if self.running:
            raise ValueError("Ya hay un pipeline en ejecución.")
        folders = parse_folders(folders, template.sources)
        sources = {}
        for src in template.sources:
            resolved = apply_override(resolve_source(src, base_folder, folders.get(src.id)), (overrides or {}).get(src.id))
            sources[src.id] = {
                "folder": resolved.folder,
                "artifacts": [a.to_dict() for a in resolved.artifacts],
                "error": resolved.error,
            }
        run = {
            "run_id": run_id,
            "template": template.to_dict(),
            "base_folder": str(base_folder),
            "run_params": dict(run_params or {}),
            "sources": sources,
            "state": RUNNING,
            "created_at": _now(),
            "finished_at": None,
            "current_step": None,
            "steps": [_fresh_step(s) for s in template.steps],
        }
        return self._launch(run)

    def resume(self, run: dict) -> dict:
        """
        Retoma una ejecución guardada: los pasos que terminaron bien conservan sus salidas (si
        siguen en disco); el resto vuelve a pendiente y se ejecuta de nuevo.
        """
        if self.running:
            raise ValueError("Ya hay un pipeline en ejecución.")
        run = _copy(run)
        for step in run["steps"]:
            outputs_present = all(Path(a["path"]).exists() for a in step.get("outputs", []))
            if step["state"] in _DONE_OK and outputs_present:
                continue
            step.update(_fresh_step_state())
        run["state"] = RUNNING
        run["finished_at"] = None
        run["current_step"] = None
        return self._launch(run)

    def cancel(self) -> None:
        self._stop.set()
        self._host.cancel_tools()

    def approve(self, run_id: str, decisions: list) -> None:
        """
        La respuesta del usuario a la propuesta de nombres: [{"key", "new", "apply"}]. Una key que
        no viene, o con apply=False, se queda con su nombre. ValueError si no hay nada esperando.
        """
        approval = self._approval
        if approval is None or not self._run or self._run.get("run_id") != run_id:
            raise ValueError("Esa ejecución no está esperando una confirmación.")
        if not isinstance(decisions, list) or not all(
            isinstance(d, dict) and isinstance(d.get("key"), str) and isinstance(d.get("new", ""), str)
            for d in decisions
        ):
            raise ValueError("La respuesta no es válida.")
        approval.decisions = decisions
        approval.event.set()

    def _launch(self, run: dict) -> dict:
        self._stop.clear()
        with self._lock:
            self._run = run
        self._publish()
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        return self.snapshot()

    # ── Hilo ───────────────────────────────────────────────────────────────────

    def _worker(self) -> None:
        remove = self._host.observe(self._on_event)
        try:
            template = self._run["template"]
            self._template = parse_template(template, TOOL_PORTS, REMOTE_TOOLS)
            halted = False
            for index, step_def in enumerate(template["steps"]):
                step = self._run["steps"][index]
                if step["state"] in _DONE_OK:
                    continue
                if self._stop.is_set():
                    self._set_step(index, state=CANCELLED, message="Cancelado antes de empezar.")
                    continue
                if halted:
                    self._set_step(index, state=BLOCKED, message="No se tradujeron los nombres: no se siguió.")
                    continue
                rename = step_def["tool"] == "translate_filenames"
                try:
                    if rename:
                        self._run_rename(index, step_def)
                    else:
                        self._run_step(index, step_def)
                except Exception as exc:  # noqa: BLE001 - un paso roto no debe colgar el pipeline
                    self._set_step(index, state=FAILED, message=describe_error(exc), finished_at=_now())
                    self._alert(index)
                if rename and self._run["steps"][index]["state"] not in _DONE_OK:
                    halted = True
        finally:
            remove()
            with self._lock:
                self._run["state"] = _final_state(self._run["steps"], self._stop.is_set())
                self._run["finished_at"] = _now()
                self._run["current_step"] = None
            self._publish()

    def _run_step(self, index: int, step_def: dict) -> None:
        desc = TOOLS[step_def["tool"]]
        label = step_def.get("label") or desc.label

        # 1) Entradas: de fuentes o de pasos anteriores que hayan terminado bien.
        inputs: dict[str, list[Artifact]] = {}
        ports = desc.ports_for(step_def["params"])
        for port in ports:
            ref = step_def["inputs"].get(port.name)
            if ref is None:
                continue
            kind, ident = parse_ref(ref)
            if kind == "source":
                src = self._run["sources"].get(ident) or {}
                arts = [Artifact.from_dict(a) for a in src.get("artifacts", [])]
            else:
                producer = next(s for s in self._run["steps"] if s["id"] == ident)
                if producer["state"] not in _DONE_OK:
                    self._set_step(index, state=BLOCKED, message=f"Depende de un paso que no terminó bien.")
                    return
                arts = [Artifact.from_dict(a) for a in producer.get("outputs", [])]
            inputs[port.name] = accepted(arts, port)

        matched, _unmatched = join_keys(desc, inputs)
        for port in ports:
            if port.required and port.name in step_def["inputs"] and not inputs.get(port.name):
                if optional_only(self._template, step_def["id"]):
                    self._set_step(index, state=SKIPPED, message="Sin archivos de entrada: se omitió (es opcional).",
                                   outputs=[], finished_at=_now())
                else:
                    self._set_step(index, state=BLOCKED, message=f"«{port.label}» no recibió ningún archivo.",
                                   finished_at=_now())
                    self._alert(index)
                return
        if desc.primary in inputs:
            inputs[desc.primary] = [a for a in inputs[desc.primary] if a.key in matched]
            if not inputs[desc.primary]:
                self._set_step(index, state=BLOCKED, message="Ningún archivo tiene pareja.")
                return

        self._set_step(index, state=RUNNING, started_at=_now(), message="Planificando...")
        with self._lock:
            self._run["current_step"] = step_def["id"]

        # 2) Destino y opciones.
        target = None
        if step_def.get("target") == "remote":
            try:
                target = self._host.remote_target(desc.remote)
            except ValueError as exc:
                self._fail(index, str(exc))
                return
        ctx = Context(self._run["base_folder"], target, self._run["run_params"], self._host)
        options = desc.build(inputs, step_def["params"], ctx)

        # 3) Plan real y qué ya está hecho.
        plan = self._host.plan(step_def["tool"], options)
        if "error" in plan:
            self._fail(index, plan["error"])
            return
        items = desc.plan_items(plan)
        key_by_input = {a.path.casefold(): a.key for a in inputs.get(desc.primary, [])}
        skip_existing = step_def.get("on_existing", "skip") == "skip"
        existed = [it for it in items if skip_existing and desc.is_complete(it, self._host)]
        if desc.id == "optimize_image":
            # Optimizar imagen ya reutiliza sola lo que cumple; "sobrescribir" no aplica.
            existed = [it for it in items if not it.needs_work]
        todo = [it for it in items if it not in existed]

        self._set_items(index, items, existed, key_by_input)

        if todo:
            # Solo se le pasa a la tool lo que falta (misma lista de entradas, filtrada).
            pending_inputs = {it.input.casefold() for it in todo}
            run_inputs = dict(inputs)
            run_inputs[desc.primary] = [a for a in inputs[desc.primary] if a.path.casefold() in pending_inputs]
            options = desc.build(run_inputs, step_def["params"], ctx)
            # El plan se vuelve a pedir con la lista filtrada: es la misma planificación que usará run_X.
            plan = self._host.plan(step_def["tool"], options)
            if "error" in plan:
                self._fail(index, plan["error"])
                return
            todo = desc.plan_items(plan)

            done = self._run_job(index, step_def, options)
            if done is None:
                return  # cancelado sin respuesta
            verified = [it for it in todo if desc.is_complete(it, self._host)]
            failed = [it for it in todo if it not in verified]
            self._finish_items(index, verified, failed)

            if done.get("cancelled"):
                self._set_step(index, state=CANCELLED, message="Cancelado.", finished_at=_now())
                return
            outputs = self._outputs(desc, step_def, existed + verified, key_by_input)
            if not verified and not existed:
                self._fail(index, done.get("error") or "La tool no produjo ninguna salida.", outputs=[])
                return
            if failed or not done.get("success"):
                message = done.get("error") or f"{len(failed)} archivo(s) no se completaron."
                self._set_step(index, state=PARTIAL, message=message, outputs=outputs, finished_at=_now(),
                               warning=done.get("warning"))
                self._alert(index)
                return
            state = WARNING if done.get("warning") else OK
            self._set_step(index, state=state, message=done.get("warning") or "", outputs=outputs,
                           finished_at=_now(), warning=done.get("warning"))
            return

        outputs = self._outputs(desc, step_def, existed, key_by_input)
        self._set_step(index, state=SKIPPED, message="Todo estaba hecho: se omitió.", outputs=outputs, finished_at=_now())

    def _run_job(self, index: int, step_def: dict, options: dict, capture: list | None = None) -> dict | None:
        step = self._run["steps"][index]
        attempt = step.get("attempt", 0) + 1
        job_id = f"pl-{self._run['run_id'][-6:]}-{step_def['id']}-{attempt}"[:64]
        waiter = _Waiter(job_id, threading.Event())
        self._waiter = waiter
        self._set_step(index, job_id=job_id, attempt=attempt, message="")
        try:
            self._host.run(step_def["tool"], {**options, "job_id": job_id})
            while not waiter.event.wait(0.2):
                if self._stop.is_set():
                    if not waiter.event.wait(CANCEL_GRACE_SECONDS):
                        self._set_step(index, state=CANCELLED, message="Cancelado.", finished_at=_now())
                        return None
                    break
            if capture is not None and waiter.preview is not None:
                capture.append(waiter.preview)
            return waiter.detail or {}
        finally:
            self._waiter = None

    def _on_event(self, event: str, detail: dict) -> None:
        waiter = self._waiter
        if waiter is None or detail.get("job_id") != waiter.job_id:
            return
        if event == EVENT_PREVIEW_READY:
            waiter.preview = detail.get("files")
        elif event == "audiotools:done":
            waiter.detail = detail
            waiter.event.set()

    # ── Traducir nombres ───────────────────────────────────────────────────────

    def _run_rename(self, index: int, step_def: dict) -> None:
        desc = TOOLS[step_def["tool"]]
        base = self._run["base_folder"]
        with self._lock:
            sources = _copy(self._run["sources"])
        files, dirs = renames.scan(base)
        protected = renames.protected_dirs(base, [s.get("folder", "") for s in sources.values()])
        gs = renames.groups(files, [d for d in dirs if d.casefold() not in protected])
        src_paths = renames.source_paths(sources)
        if not gs:
            self._set_step(index, state=SKIPPED, message="La carpeta base no tiene archivos.", finished_at=_now())
            return

        self._set_step(index, state=RUNNING, started_at=_now(), message="Revisando los nombres...")
        with self._lock:
            self._run["current_step"] = step_def["id"]
        entries = renames.translation_entries(gs)
        if not entries:
            self._set_rename_items(index, gs, src_paths, {}, set(), set())
            self._set_step(index, state=SKIPPED, message="Todos los nombres ya parecen estar en inglés.",
                           finished_at=_now())
            return

        target = None
        if step_def.get("target") == "remote":
            try:
                target = self._host.remote_target(desc.remote)
            except ValueError as exc:
                self._fail(index, str(exc))
                return
        ctx = Context(self._run["base_folder"], target, self._run["run_params"], self._host)
        options = desc.build({"files": entries}, step_def["params"], ctx)

        result: list = []
        done = self._run_job(index, step_def, options, capture=result)
        if done is None:
            return  # cancelado sin respuesta
        if done.get("cancelled"):
            self._set_step(index, state=CANCELLED, message="Cancelado.", finished_at=_now())
            return
        if not done.get("success") or not result:
            self._fail(index, done.get("error") or "La tool no devolvió los nombres traducidos.")
            return

        rows = renames.proposals(gs, renames.translated_stems(gs, result[0]))
        if step_def["params"].get("confirm"):
            decisions = self._await_approval(index, step_def, rows)
            if decisions is None:
                return  # cancelado mientras esperaba
            wanted = {d["key"]: d.get("new", "") for d in decisions if d.get("apply", True)}
            rows = renames.proposals(gs, {r["key"]: wanted[r["key"]] for r in rows if r["key"] in wanted})

        accepted = {r["key"]: r["new"] for r in rows if not r["conflict"]}
        conflicts = [r for r in rows if r["conflict"]]
        outcome = self._host.apply_renames(renames.rename_pairs(gs, accepted)) if accepted else {}
        renamed = outcome.get("renamed", [])
        mapping = renames.final_paths(base, renamed, src_paths)
        errors = outcome.get("errors", [])
        with self._lock:
            self._run["sources"] = renames.remap_sources(self._run["sources"], mapping)
        failed_paths = {e["path"].casefold() for e in errors}
        conflict_keys = {r["key"] for r in conflicts}
        self._set_rename_items(index, gs, src_paths, mapping, failed_paths, conflict_keys)

        dir_paths = {p.casefold() for g in gs if g.get("is_dir") for p in g["paths"]}
        n_dirs = sum(1 for r in renamed if r["old"].casefold() in dir_paths)
        parts = [f"{len(renamed) - n_dirs} archivo(s)" + (f" y {n_dirs} carpeta(s)" if n_dirs else "")
                 + " renombrado(s)."]
        if conflicts:
            parts.append(f"{len(conflicts)} nombre(s) sin cambiar por conflicto: "
                         + "; ".join(f"{r['old']} → {r['new']}: {r['conflict']}" for r in conflicts[:3])
                         + ("…" if len(conflicts) > 3 else ""))
        if errors:
            parts.append(f"{len(errors)} no se pudieron renombrar: " + errors[0].get("error", ""))
            self._set_step(index, state=PARTIAL, message=" ".join(parts), finished_at=_now(), approval=None)
            self._alert(index)
            return
        state = WARNING if conflicts else OK
        self._set_step(index, state=state, message=" ".join(parts), finished_at=_now(), approval=None,
                       warning=parts[1] if conflicts else None)

    def _await_approval(self, index: int, step_def: dict, rows: list) -> list | None:
        approval = _Approval(step_def["id"], threading.Event())
        self._approval = approval
        try:
            self._set_step(index, state=AWAITING, approval=_copy(rows),
                           message="Revisa los nombres traducidos y confirma para seguir.")
            # Aviso (parpadeo + sonido) sin el evento de fallo: no falló nada, espera al usuario.
            try:
                self._host.alert()
            except Exception:  # noqa: BLE001 - avisar es best-effort
                pass
            while not approval.event.wait(0.2):
                if self._stop.is_set():
                    self._set_step(index, state=CANCELLED, message="Cancelado.", finished_at=_now(), approval=None)
                    return None
            self._set_step(index, state=RUNNING, message="Renombrando...")
            return approval.decisions or []
        finally:
            self._approval = None

    def _set_rename_items(self, index, gs, src_paths, mapping, failed_paths, conflict_keys) -> None:
        # Solo los archivos de las fuentes: son los que siguen por los demás pasos (la matriz).
        wanted = {p.casefold() for p in src_paths}
        rows = []
        for g in gs:
            for path in g["paths"]:
                if path.casefold() not in wanted:
                    continue
                new = mapping.get(path.casefold())
                failed = path.casefold() in failed_paths or g["key"] in conflict_keys
                rows.append({
                    "key": renames.file_key(new) if new else g["key"],
                    "input": path,
                    "output": new or path,
                    "state": ITEM_OK if new else (ITEM_FAILED if failed else ITEM_EXISTED),
                })
        self._set_step(index, items=rows)

    # ── Registro de estado ─────────────────────────────────────────────────────

    def _outputs(self, desc, step_def, items: list[PlanItem], key_by_input) -> list[dict]:
        attrs = desc.output_attrs(step_def["params"])
        out = []
        for it in items:
            key = key_by_input.get(it.input.casefold())
            if key is None:
                continue
            out.append(Artifact(it.output, desc.output.kind, key, attrs).to_dict())
        return out

    def _set_items(self, index, items, existed, key_by_input) -> None:
        existed_ids = {id(it) for it in existed}
        rows = [
            {
                "key": key_by_input.get(it.input.casefold(), ""),
                "input": it.input,
                "output": it.output,
                "state": ITEM_EXISTED if id(it) in existed_ids else ITEM_PENDING,
            }
            for it in items
        ]
        self._set_step(index, items=rows)

    def _finish_items(self, index, verified, failed) -> None:
        ok = {it.output.casefold() for it in verified}
        bad = {it.output.casefold() for it in failed}
        with self._lock:
            for row in self._run["steps"][index]["items"]:
                if row["output"].casefold() in ok:
                    row["state"] = ITEM_OK
                elif row["output"].casefold() in bad:
                    row["state"] = ITEM_FAILED
        self._publish()

    def _fail(self, index: int, message: str, outputs: list | None = None) -> None:
        fields = {"state": FAILED, "message": message, "finished_at": _now()}
        if outputs is not None:
            fields["outputs"] = outputs
        self._set_step(index, **fields)
        self._alert(index)

    def _set_step(self, index: int, **fields) -> None:
        with self._lock:
            self._run["steps"][index].update(fields)
        self._publish()

    def _alert(self, index: int) -> None:
        with self._lock:
            step = dict(self._run["steps"][index])
            tpl_step = self._run["template"]["steps"][index]
        label = tpl_step.get("label") or TOOLS[tpl_step["tool"]].label
        self._host.emit(EVENT_ALERT, {
            "run_id": self._run["run_id"],
            "step_id": step["id"],
            "step_label": label,
            "state": step["state"],
            "message": step.get("message") or "",
        })
        try:
            self._host.alert()
        except Exception:  # noqa: BLE001 - avisar es best-effort
            pass

    def _publish(self) -> None:
        snap = self.snapshot()
        if snap is None:
            return
        try:
            self._store.save_run(snap)
        except Exception:  # noqa: BLE001 - no poder guardar no debe cortar la ejecución
            pass
        self._host.emit(EVENT_RUN, {"run_id": snap["run_id"], "run": snap})


def _fresh_step_state() -> dict:
    return {
        "state": PENDING, "message": "", "items": [], "outputs": [], "job_id": None,
        "started_at": None, "finished_at": None, "warning": None, "approval": None,
    }


def _fresh_step(step) -> dict:
    return {"id": step.id, "attempt": 0, **_fresh_step_state()}


def _final_state(steps: list[dict], stopped: bool) -> str:
    states = [s["state"] for s in steps]
    if stopped or CANCELLED in states:
        return CANCELLED
    if FAILED in states or BLOCKED in states:
        return FAILED
    if PARTIAL in states:
        return PARTIAL
    if WARNING in states:
        return WARNING
    return OK


def _copy(value):
    import copy

    return copy.deepcopy(value)
