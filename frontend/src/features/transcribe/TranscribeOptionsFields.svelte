<script>
   /**
    * TranscribeOptionsFields.svelte
    * ───────────────────────────────
    * Los campos de opciones de Transcribe (dispositivo, modelo, idioma, compute type, beam size,
    * formato, subcarpeta y el modal de opciones adicionales). Lo usan la vista de la tool y los pasos
    * del Pipeline; no sabe de archivos, planes ni ejecución.
    *
    * Props:
    *   cfg           el objeto que se edita (ver transcribeOptions.js::TRANSCRIBE_DEFAULT_CFG)
    *   caps          appConfig.transcription
    *   remote        true si se ejecuta en el mediador (cambia la lista de modelos)
    *   remoteModels  modelos del mediador (null = todavía no se conocen)
    *   showOutputHint  muestra "→ transcriptions/<carpeta>/" bajo la subcarpeta
    */

   import Modal from "@shared/ui/Modal.svelte";
   import Field from "@shared/ui/Field.svelte";
   import Select from "@shared/ui/Select.svelte";
   import SegmentedControl from "@shared/ui/SegmentedControl.svelte";
   import SwitchField from "@shared/ui/SwitchField.svelte";
   import { resolveTranscribe } from "./transcribeOptions.js";

   let { cfg, caps, remote = false, remoteModels = null, showOutputHint = true } = $props();

   const eff = $derived(resolveTranscribe(cfg, caps, { remote, remoteModels }));

   const outputHint = $derived(`transcriptions/${eff.subfolderInput.trim() || eff.languageLabel}/`);

   let showAdditionalOptions = $state(false);

   function changeLanguage(code) {
      cfg.language = code;
      cfg.outputSubfolder = ""; // al cambiar el idioma, la carpeta vuelve a ser la suya
   }
</script>

<!-- Fila 1: dispositivo -->
<Field
   label="Device"
   help="CUDA usa la GPU NVIDIA para acelerar la transcripción. CPU es más lento pero funciona en cualquier máquina."
>
   <SegmentedControl
      label="Device"
      fill
      size="sm"
      value={eff.device}
      options={caps.devices.map((d) => ({ value: d, label: d.toUpperCase() }))}
      onchange={(d) => (cfg.device = d)}
   />
</Field>

<!-- Fila 2: modelo, idioma y compute type -->
<div class="grid grid-cols-1 gap-4 sm:grid-cols-3">
   <Field
      label="Modelo"
      for="transcribe-model"
      class="min-w-0"
      help="Modelos más grandes suelen ser más precisos, pero consumen más memoria y tardan más."
   >
      <Select
         id="transcribe-model"
         value={eff.modelSize}
         options={eff.modelOptions}
         onchange={(v) => (cfg.modelSize = v)}
         disabled={remote && eff.modelOptions.length === 0}
      />
      {#if remote && eff.modelOptions.length === 0}
         <span class="text-xs text-yellow-400">No hay modelos disponibles en este mediador.</span>
      {/if}
   </Field>

   <Field
      label="Idioma"
      for="transcribe-language"
      class="min-w-0"
      help="Selecciona el idioma del audio para mejorar la precisión y velocidad de la transcripción."
   >
      <Select
         id="transcribe-language"
         value={eff.language}
         options={caps.languages.map((l) => ({ value: l.code, label: l.label }))}
         onchange={changeLanguage}
      />
   </Field>

   <Field
      label="Compute type"
      for="transcribe-compute-type"
      class="min-w-0"
      help="Controla la precisión numérica y el uso de memoria del modelo."
   >
      <Select
         id="transcribe-compute-type"
         value={eff.computeType}
         options={eff.computeOptions}
         onchange={(v) => (cfg.computeType = v)}
      />
   </Field>
</div>

<!-- Fila 3: beam size, formato y subcarpeta -->
<div class="grid grid-cols-1 gap-4 border-t border-white/5 pt-4 sm:grid-cols-3">
   <Field
      label="Beam size"
      for="beam-size"
      class="min-w-0"
      help="Número de hipótesis que el modelo evalúa en paralelo. Un valor más alto puede mejorar el resultado, pero es más lento."
   >
      <Select
         id="beam-size"
         value={eff.beamSize}
         options={caps.beam_sizes}
         onchange={(v) => (cfg.beamSize = Number(v))}
      />
   </Field>

   <Field
      label="Formato de salida"
      for="transcribe-output-format"
      class="min-w-0"
      help="SRT es el formato estándar para subtítulos. VTT es compatible con HTML5 y TXT exporta solo el texto."
   >
      <Select
         id="transcribe-output-format"
         value={eff.outputFormat}
         options={caps.output_formats.map((fmt) => ({ value: fmt, label: "." + fmt }))}
         onchange={(v) => (cfg.outputFormat = v)}
      />
   </Field>

   <Field
      label="Subcarpeta de salida"
      for="subfolder"
      class="min-w-0"
      help="Los archivos se guardan en ./transcriptions/[subcarpeta]. Al cambiar el idioma, esta se actualiza al nombre correspondiente; también puedes editarla manualmente."
   >
      <input
         id="subfolder"
         type="text"
         value={eff.subfolderInput}
         oninput={(event) => (cfg.outputSubfolder = event.currentTarget.value)}
         placeholder={eff.languageLabel}
         class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50"
      />
      <!-- Línea reservada aunque no haya carpeta base: así no empuja lo de abajo al elegirla. -->
      <span class="min-h-4 truncate text-xs text-white/20">{showOutputHint ? `→ ${outputHint}` : ""}</span>
   </Field>
</div>

<!-- Opciones adicionales (estilo link sutil) -->
<button
   type="button"
   class="self-start text-xs text-white/40 hover:text-white/70 transition-colors cursor-pointer"
   onclick={() => (showAdditionalOptions = true)}
>
   Opciones adicionales
</button>

{#if showAdditionalOptions}
   <Modal
      onClose={() => (showAdditionalOptions = false)}
      size="xl"
      height="max-85"
      labelledby="additional-options-title"
      class="gap-4 overflow-y-auto"
   >
      <header class="flex shrink-0 items-center justify-between gap-3">
         <div class="flex flex-col gap-1">
            <h2 id="additional-options-title" class="text-sm font-semibold text-white">Opciones adicionales</h2>
            <p class="text-xs text-white/35">Parámetros avanzados de la transcripción.</p>
         </div>
         <button
            type="button"
            class="rounded-md px-2 py-1 text-white/40 transition-colors hover:text-white cursor-pointer"
            aria-label="Cerrar"
            onclick={() => (showAdditionalOptions = false)}
         >
            ✕
         </button>
      </header>

      <SwitchField
         checked={eff.vadFilter}
         onchange={(value) => (cfg.vadFilter = value)}
         label="VAD filter"
         help="Detecta y omite los silencios del audio antes de transcribir. Puede ayudar especialmente en audios con pausas largas."
      />

      <SwitchField
         checked={eff.conditionOnPrev}
         onchange={(value) => (cfg.conditionOnPrev = value)}
         label="Condition on previous text"
         help="Usa el texto transcrito anteriormente como contexto para el siguiente segmento. Puede mejorar la coherencia, pero también causar alucinaciones en audios largos."
      />

      <SwitchField
         checked={eff.wordTimestamps}
         onchange={(value) => (cfg.wordTimestamps = value)}
         label="Word timestamps"
         help="Calcula timestamps más precisos a nivel de palabra."
      />

      <Field
         label="Initial prompt"
         for="transcribe-initial-prompt"
         help="Texto inicial que guía el estilo de transcripción. Puede influir en el idioma, la puntuación y el formato. El valor predeterminado se configura en config.py."
      >
         <textarea
            id="transcribe-initial-prompt"
            value={eff.initialPrompt}
            oninput={(event) => (cfg.initialPrompt = event.currentTarget.value)}
            rows="4"
            placeholder="Sin prompt..."
            class="resize-y rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-xs text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50"
         ></textarea>
      </Field>

      <footer class="flex justify-end border-t border-white/5 pt-3">
         <button
            type="button"
            class="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-indigo-500 cursor-pointer"
            onclick={() => (showAdditionalOptions = false)}
         >
            Listo
         </button>
      </footer>
   </Modal>
{/if}
