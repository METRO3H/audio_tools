<script>
   import { bridge } from "@shared/services/bridge.svelte.js";
   import { progress } from "@shared/state/progress.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { useToolRun } from "@shared/state/useToolRun.svelte.js";
   import { persisted } from "@shared/state/persisted.svelte.js";
   import { usePlan } from "@shared/state/usePlan.svelte.js";
   import { useFileSelection } from "@shared/state/useFileSelection.svelte.js";
   import { useExecutionTarget } from "@shared/state/useExecutionTarget.svelte.js";

   import ProcessingView from "@shared/components/ProcessingView.svelte";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import ExecutionModeGate from "@shared/components/ExecutionModeGate.svelte";
   import FileList from "@shared/components/FileList.svelte";
   import BaseFolderPicker from "@shared/components/BaseFolderPicker.svelte";
   import SwitchField from "@shared/ui/SwitchField.svelte";
   import TranscribeOptionsFields from "./TranscribeOptionsFields.svelte";
   import {
      TRANSCRIBE_DEFAULT_CFG,
      planCfg,
      resolveInitialPrompt,
      resolveTranscribe,
      transcribeBackendOptions,
   } from "./transcribeOptions.js";

   let { goHome } = $props();

   const job = useToolRun("run_transcribe");

   // ── Dónde se ejecuta: esta PC o el mediador de la red ────────────────────────
   const target = useExecutionTarget({ check: () => bridge.check_remote_server() });

   // ── Preferencias que se recuerdan entre sesiones ─────────────────────────────
   // Qué se guarda y cómo se resuelve contra lo que sabe el backend: ver transcribeOptions.js
   // (lo comparte con los pasos del Pipeline).
   const cfg = persisted("transcribe_config", { ...TRANSCRIBE_DEFAULT_CFG });

   // Omitir los audios que ya tienen transcripción: es lo que permite retomar un lote que se cortó
   // (cada .srt se escribe apenas llega). Va aparte de transcribe_config porque no es una opción
   // de whisper (los pasos del Pipeline tienen su propio "si ya existe"). Por defecto, activado en
   // remoto —donde un corte es más probable— y no en local, como siempre.
   const resume = persisted("transcribe_resume", { skipExistingRemote: true, skipExistingLocal: false });
   const skipKey = $derived(target.mode === "remote" ? "skipExistingRemote" : "skipExistingLocal");

   // Lo que el backend sabe hacer (modelos, dispositivos, idiomas...) y sus valores por defecto.
   const caps = $derived(appConfig.transcription);

   // ── Valores efectivos ────────────────────────────────────────────────────────

   // Sin el prompt (planCfg): escribirlo no debe volver a pedir el plan.
   const eff = $derived(
      resolveTranscribe(planCfg(cfg), caps, {
         remote: target.mode === "remote",
         remoteModels: target.mode === "remote" && target.remote ? target.remote.models : null,
      }),
   );
   const modelSize = $derived(eff.modelSize);
   const initialPrompt = $derived(resolveInitialPrompt(cfg, caps));

   // ── Archivos ─────────────────────────────────────────────────────────────────

   // Los audios con los que se va a trabajar: se detectan en la carpeta base (./audios/parts o
   // ./audios) o se eligen a mano.
   const selection = useFileSelection({
      scan: (folder) => bridge.scan_audio_parts_or_audios(folder),
      pick: () =>
         bridge.pick_files(
            (appConfig.mediaExtensions.audio ?? []).map((ext) => "*" + ext),
            appConfig.baseFolder,
            "audio",
         ),
      emptyHint: "No se encontraron audios",
      formatDetected: (n, result) => `✓ ${n} archivo(s) detectados desde ${result.source}`,
   });

   const fileInfos = $derived(selection.files);

   // ── Plan ─────────────────────────────────────────────────────────────────────

   // Opciones con las que se pide el plan, o null si todavía no hay con qué planificar. El backend
   // decide dónde queda cada transcripción, detecta nombres repetidos, valida la subcarpeta y avisa
   // de las salidas que ya existen. No incluye el prompt: no cambia el plan y se escribe por teclas.
   const planOptions = $derived.by(() => {
      if (!target.target || !fileInfos.length || !appConfig.baseFolder || !caps.model_sizes.length) return null;
      if (target.mode === "remote" && !modelSize) return null;
      return {
         file_paths: fileInfos.map((f) => f.path),
         base_folder: appConfig.baseFolder,
         ...transcribeBackendOptions(eff),
         target: target.target,
         durations: fileInfos.map((f) => (f.duration_seconds > 0 ? f.duration_seconds : null)),
      };
   });

   // plan = { output_dir, files: [{ index, name, path, duration, output, output_name, exists }], total_duration } | null
   const planState = usePlan(() => planOptions, (options) => bridge.plan_transcribe(options));
   const plan = $derived(planState.value);
   const planError = $derived(planState.error);
   const planPending = $derived(planState.pending);

   const skipExisting = $derived(!!resume[skipKey]);
   const existing = $derived((plan?.files ?? []).filter((f) => f.exists).map((f) => f.output_name));
   // Lo que de verdad se va a transcribir (sin los ya hechos, si se omiten).
   const runFiles = $derived((plan?.files ?? []).filter((f) => !(skipExisting && f.exists)));
   const allDone = $derived(!!plan && plan.files.length > 0 && runFiles.length === 0);

   // Filas de ProcessingView: las de la corrida en curso (los índices de los eventos son los de
   // esa lista, no los del plan completo).
   let runningFiles = $state([]);
   const processingFiles = $derived.by(() => {
      const sizeByPath = new Map(fileInfos.map((f) => [f.path, f.size_mb]));
      return runningFiles.map((f) => ({
         name: f.name,
         size_mb: sizeByPath.get(f.path) ?? 0,
         duration_seconds: f.duration,
         path: f.path,
      }));
   });

   // No se ejecuta con una consulta de plan en vuelo: el plan que se ve podría no ser el último.
   const canRun = $derived(!!plan && !planPending && !progress.running && runFiles.length > 0);

   // ── Ejecutar ─────────────────────────────────────────────────────────────────

   async function run() {
      if (!canRun) return;
      const keep = new Set(runFiles.map((f) => f.path));
      const indices = planOptions.file_paths.map((p, i) => (keep.has(p) ? i : -1)).filter((i) => i >= 0);
      runningFiles = runFiles;
      await job.start({
         ...planOptions,
         file_paths: indices.map((i) => planOptions.file_paths[i]),
         durations: indices.map((i) => planOptions.durations[i]),
         initial_prompt: initialPrompt,
      });
   }
</script>

{#if target.mode === null}
   <ExecutionModeGate
      title="Transcribe"
      {goHome}
      {target}
      remoteTitle="Transcribir en remoto"
      remoteDescription="Usa el server mediador de la red para transcribir sin cargar el modelo en esta PC."
      localTitle="Transcribir en esta PC"
      localDescription="Carga el modelo localmente, como siempre."
   />
{:else if job.processing}
   <ProcessingView
      title="Transcribe"
      {goHome}
      fileInfos={processingFiles}
      outputPath={plan?.output_dir ?? ""}
      showOpenFile={false}
      enableFileLogs={true}
      onCancel={job.cancel}
      onBack={job.back}
   />
{:else}
   <div class="flex h-full flex-col">
      <ViewHeader title={target.mode === "remote" ? "Transcribe (remoto)" : "Transcribe"} {goHome} />

      <main class="flex flex-1 flex-col items-center overflow-y-auto px-8 py-10">
         <div class="flex w-full max-w-lg flex-col gap-5">
            <button
               class="self-start text-xs text-white/30 hover:text-white transition-colors cursor-pointer"
               onclick={target.change}
            >
               ← Cambiar modo (local/remoto)
            </button>

            <!-- Carpeta base con botón abrir -->
            <BaseFolderPicker onPick={selection.loadFromFolder} />

            <!-- Archivos -->
            <FileList
               fileInfos={selection.files}
               autoHint={selection.hint}
               loading={selection.loading}
               height="fixed"
               onPickFiles={selection.pickFiles}
               onRemove={selection.remove}
               emptyText={appConfig.baseFolder ? "No se encontraron audios" : "Selecciona una carpeta base primero"}
            />

            <TranscribeOptionsFields
               {cfg}
               {caps}
               remote={target.mode === "remote"}
               remoteModels={target.mode === "remote" && target.remote ? target.remote.models : null}
               showOutputHint={!!appConfig.baseFolder}
            />

            <SwitchField
               bind:checked={resume[skipKey]}
               label="Omitir los ya transcritos"
               help="Los audios que ya tienen su transcripción en la carpeta de salida no se vuelven a procesar: sirve para retomar un lote que se cortó."
            />

            <!-- Ejecutar -->
            <button
               class="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-medium
                 text-white transition-colors hover:bg-indigo-500 cursor-pointer
                 disabled:opacity-30 disabled:cursor-not-allowed"
               onclick={run}
               disabled={!canRun}
            >
               Ejecutar transcripción
            </button>

            <!-- Lo que llega con el plan va DEBAJO del botón: así, al aparecer, no mueve nada de arriba. -->
            <!-- Estado del plan -->
            {#if allDone}
               <span class="text-xs text-emerald-400 break-words">
                  Todos los audios ya tienen su transcripción: no queda nada por hacer.
               </span>
            {:else if existing.length}
               <span class="text-xs {skipExisting ? 'text-white/40' : 'text-yellow-400'} break-words">
                  Ya existen y {skipExisting ? "se omitirán" : "se sobrescribirán"}: {existing.slice(0, 3).join(", ")}{existing.length >
                  3
                     ? ` y ${existing.length - 3} más`
                     : ""}
               </span>
            {/if}
            {#if planError}
               <span role="alert" class="text-xs text-red-400 break-words">{planError}</span>
            {/if}
         </div>
      </main>
   </div>
{/if}
