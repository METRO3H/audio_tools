<script>
   /**
    * StepOptionsModal.svelte
    * ────────────────────────
    * Las opciones de un paso, con el MISMO formulario que la tool (TranscribeOptionsFields,
    * AudioToVideoOptionsFields, TranslationSettings, OptimizeImageFields, EmbedSubtitlesFields).
    * Edita `step.ui` en el lugar; el editor recalcula `params` al guardar.
    *
    * Props:
    *   step     el paso (objeto reactivo del editor)
    *   tool     su entrada del catálogo
    *   onClose  cerrar
    */

   import { bridge } from "@shared/services/bridge.svelte.js";
   import { appConfig } from "@shared/state/config.svelte.js";
   import Modal from "@shared/ui/Modal.svelte";
   import Field from "@shared/ui/Field.svelte";
   import Select from "@shared/ui/Select.svelte";
   import SwitchField from "@shared/ui/SwitchField.svelte";
   import TranslationSettings from "@shared/components/TranslationSettings.svelte";
   import TranscribeOptionsFields from "@transcribe/TranscribeOptionsFields.svelte";
   import AudioToVideoOptionsFields from "@audio-to-video/AudioToVideoOptionsFields.svelte";
   import OptimizeImageFields from "@optimize-image/OptimizeImageFields.svelte";
   import EmbedSubtitlesFields from "@embed-subtitles/EmbedSubtitlesFields.svelte";

   let { step, tool, onClose } = $props();

   const inputClass =
      "w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-white placeholder-white/20 outline-none transition-colors focus:border-indigo-500/50";

   // ── Audio → Video: encoders de esta PC ───────────────────────────────────────
   let available = $state({ cpu: true });
   let detecting = $state(false);
   let detectError = $state("");

   // ── Translate: idiomas de los prompts y modelos ──────────────────────────────
   let languages = $state([]);
   let models = $state([]);
   let modelsHint = $state("");

   $effect(() => {
      if (step.tool === "audio_to_video") {
         detecting = true;
         Promise.resolve()
            .then(() => bridge.detect_encoders())
            .then((r) => (available = r))
            .catch(() => (detectError = "No se pudieron detectar los encoders. Solo se ofrece CPU."))
            .finally(() => (detecting = false));
      }
      if (step.tool === "translate" || step.tool === "translate_filenames") {
         Promise.resolve()
            .then(() => bridge.list_prompt_languages())
            .then((l) => (languages = l ?? []))
            .catch(() => (languages = []));
      }
   });

   // Los modelos dependen de dónde corre el paso: los de /models o los del mediador.
   $effect(() => {
      if (step.tool !== "translate" && step.tool !== "translate_filenames") return;
      const remote = step.target === "remote";
      modelsHint = "";
      (async () => {
         try {
            if (remote) {
               const r = await bridge.check_remote_translation_server();
               models = r?.found ? r.models : [];
               if (!r?.found) modelsHint = "No se encontró el mediador ahora: se podrá elegir el modelo cuando esté prendido.";
            } else {
               models = await bridge.list_translation_models();
            }
         } catch {
            models = [];
         }
      })();
   });

   const target = $derived({ mode: step.target });
   const languageOptions = $derived(
      (languages.includes(step.ui.sourceLanguage) || !step.ui.sourceLanguage ? languages : [step.ui.sourceLanguage, ...languages]).map(
         (l) => ({ value: l, label: l }),
      ),
   );
</script>

<Modal {onClose} size="xl" height="max-85" labelledby="step-options-title" class="gap-4 overflow-y-auto">
   <header class="flex shrink-0 items-center justify-between gap-3">
      <div class="flex flex-col gap-1">
         <h2 id="step-options-title" class="text-sm font-semibold text-white">Opciones: {tool.label}</h2>
         <p class="text-xs text-white/35">Los mismos ajustes que la tool. Se guardan en la plantilla, no en la tool.</p>
      </div>
      <button type="button" class="rounded-md px-2 py-1 text-white/40 transition-colors hover:text-white" aria-label="Cerrar" onclick={onClose}>
         ✕
      </button>
   </header>

   <Field label="Nombre del paso (opcional)" for="step-label">
      <input id="step-label" type="text" bind:value={step.label} placeholder={tool.label} class={inputClass} />
   </Field>

   {#if step.tool === "transcribe"}
      <TranscribeOptionsFields cfg={step.ui} caps={appConfig.transcription} remote={step.target === "remote"} />
   {:else if step.tool === "audio_to_video"}
      <AudioToVideoOptionsFields
         cfg={step.ui}
         caps={appConfig.videoEncoding}
         {available}
         {detecting}
         {detectError}
         hasImage={!!step.inputs.image}
      />
   {:else if step.tool === "translate"}
      <Field
         label="Idioma de origen"
         for="step-source-language"
         help="El idioma de los .srt: decide qué prompt y qué glosario se usan (los mismos que en Translate)."
      >
         <Select
            id="step-source-language"
            value={step.ui.sourceLanguage}
            options={languageOptions.length ? languageOptions : [{ value: "", label: "Sin idiomas con prompt" }]}
            onchange={(v) => (step.ui.sourceLanguage = v)}
         />
      </Field>
      <TranslationSettings {target} {models} store={step.ui.settings} noModelsLabel="Sin modelos" />
      <span class="min-h-4 text-xs text-yellow-400">{modelsHint}</span>
      <Field label="Subcarpeta de salida" for="step-translate-subfolder" help="Las traducciones se guardan en ./transcriptions/[subcarpeta].">
         <input id="step-translate-subfolder" type="text" bind:value={step.ui.outputSubfolder} placeholder="english" class={inputClass} />
      </Field>
      <p class="text-xs text-white/30">El título y la info de la obra se piden al ejecutar (cambian con cada obra).</p>
   {:else if step.tool === "translate_filenames"}
      <Field
         label="Idioma de origen"
         for="step-source-language"
         help="El idioma de los nombres: decide qué prompt de nombres y qué glosario se usan (los mismos que en Translate)."
      >
         <Select
            id="step-source-language"
            value={step.ui.sourceLanguage}
            options={languageOptions.length ? languageOptions : [{ value: "", label: "Sin idiomas con prompt" }]}
            onchange={(v) => (step.ui.sourceLanguage = v)}
         />
      </Field>
      <TranslationSettings {target} {models} store={step.ui.settings} noModelsLabel="Sin modelos" />
      <span class="min-h-4 text-xs text-yellow-400">{modelsHint}</span>
      <SwitchField
         bind:checked={step.ui.confirm}
         label="Pedir confirmación antes de renombrar"
         help="Apagado, renombra solo y sigue con los demás pasos. Encendido, el pipeline se detiene a mostrar los nombres traducidos (editables) y sigue cuando los confirmas."
      />
      <p class="text-xs text-white/30">
         Renombra en su lugar los archivos y carpetas de la carpeta base con nombres en japonés, chino o coreano, una vez por
         nombre: los de audios/se y audios/noSe que se llaman igual reciben el mismo nombre nuevo. No toca las carpetas de las
         fuentes (audios, SEあり, images…). La info del publisher se pide al ejecutar.
      </p>
   {:else if step.tool === "optimize_image"}
      <OptimizeImageFields values={step.ui} />
   {:else if step.tool === "embed_subtitles"}
      <EmbedSubtitlesFields values={step.ui} idPrefix="step-embed" />
   {/if}

   <footer class="flex justify-end border-t border-white/5 pt-3">
      <button type="button" class="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-indigo-500" onclick={onClose}>
         Listo
      </button>
   </footer>
</Modal>
