<script>
   /**
    * TranslationSettings.svelte
    * ───────────────────────────
    * Modelo + GPU layers/contexto/temperatura, para las 3 tools de traducción
    * (.srt, chapters, filenames). nGpuLayers/nCtx/temperature/selectedModel se
    * guardan por separado según el modo (local vs remoto: los valores pensados
    * para la GPU de esta PC no tienen por qué servir para la del mediador, y
    * viceversa — confirmado al diseñar esto, se mantiene).
    *
    * Dos persisted() fijos, uno por modo, creados los dos desde que el
    * componente arranca: persisted() necesita una clave fija desde la
    * inicialización, y acá el modo (`target.mode`) recién se sabe después de
    * consultar al mediador (async) — por eso no se puede crear uno solo con
    * una clave que dependa de `target.mode`. En vez de eso, los dos existen
    * siempre y `settings` (bindable) apunta al que corresponda.
    *
    * `settings` es el store activo en sí (no una copia): el padre lee y
    * escribe `settings.selectedModel` / `.nGpuLayers` / `.nCtx` / `.temperature`
    * directo (acá mismo, con bind:value) y persisted() ya se encarga de
    * guardarlo solo. No hay efectos de sincronización en ningún sentido —
    * nada que pueda desincronizarse entre sí.
    *
    * Props:
    *   target          el objeto de useExecutionTarget (decide local/remoto)
    *   models           lista de nombres de modelo a mostrar en el combo
    *   storageKey        prefijo de las 2 claves de localStorage, p. ej.
    *                    "translate_srt" -> translate_srt_local_config /
    *                    translate_srt_remote_config
    *   settings          $bindable: el store activo ({selectedModel, nGpuLayers,
    *                    nCtx, temperature}) — undefined hasta que target.mode
    *                    se resuelve
    *   noModelsLabel      texto del combo cuando `models` está vacío
    *   remoteNoModelsHint  texto de aviso (opcional) cuando el modo es remoto y
    *                    `models` está vacío — p. ej. qué carpeta llenar en el mediador
    *   store            opcional: un objeto {selectedModel, nGpuLayers, nCtx, temperature} que se
    *                    edita en lugar de los dos persisted() (lo usan los pasos del Pipeline, cuyos
    *                    valores viven en la plantilla y no en localStorage). Con `store` no hace
    *                    falta storageKey y no se escribe nada en localStorage.
    */

   import Field from "@shared/ui/Field.svelte";
   import Select from "@shared/ui/Select.svelte";
   import { untrack } from "svelte";
   import { persisted } from "@shared/state/persisted.svelte.js";

   let {
      target,
      models = [],
      storageKey,
      settings = $bindable(),
      noModelsLabel = "Sin modelos",
      remoteNoModelsHint = "",
      store = null,
   } = $props();

   // storageKey es fijo por instancia (cada vista pasa un literal, p. ej. "translate_srt"); no
   // está pensado para cambiar en caliente — igual que persisted() en sí, que solo se puede
   // llamar durante la inicialización. untrack() lo deja explícito en vez de que Svelte avise
   // "esto solo captura el valor inicial" como si fuera sin querer.
   const external = untrack(() => store);
   const key = untrack(() => storageKey);
   const local = external
      ? null
      : persisted(`${key}_local_config`, {
           selectedModel: "",
           nGpuLayers: 20,
           nCtx: 4096,
           temperature: 0.3,
        });
   const remote = external
      ? null
      : persisted(`${key}_remote_config`, {
           selectedModel: "",
           nGpuLayers: 0,
           nCtx: 4096,
           temperature: 0.3,
        });

   $effect(() => {
      if (external) {
         settings = target.mode ? external : undefined;
         return;
      }
      settings = target.mode === "remote" ? remote : target.mode === "local" ? local : undefined;
   });

   // Si no hay modelo elegido todavía, o el guardado ya no está en la lista actual (se borró el
   // .gguf, cambió de PC, el mediador tiene otros...), cae al primero disponible en vez de
   // quedar vacío o apuntando a un modelo fantasma que ya no existe.
   $effect(() => {
      if (settings && models.length && !models.includes(settings.selectedModel)) {
         settings.selectedModel = models[0];
      }
   });
</script>

{#if settings}
   <div class="flex flex-col gap-4 border-t border-white/5 pt-4">
      <Field
         label="Modelo"
         for="translationSettingsModel"
         help="Modelo .gguf que traduce. En esta PC se listan los de /models; en remoto, los que tiene el mediador."
      >
         <Select
            id="translationSettingsModel"
            value={settings.selectedModel}
            options={models.length ? models : [{ value: "", label: noModelsLabel }]}
            onchange={(m) => (settings.selectedModel = m)}
            disabled={!models.length}
         />
         {#if target.mode === "remote" && !models.length && remoteNoModelsHint}
            <span class="text-xs text-yellow-400">{remoteNoModelsHint}</span>
         {/if}
      </Field>

      <div class="grid grid-cols-3 gap-4">
         <Field
            label="GPU layers"
            for="translationSettingsGpuLayers"
            class="min-w-0"
            help="Capas del modelo que se cargan en la GPU. Más capas es más rápido pero usa más VRAM; 0 usa solo la CPU."
         >
            <input id="translationSettingsGpuLayers" type="number" bind:value={settings.nGpuLayers} min="0" class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-center text-sm text-white outline-none transition-colors focus:border-indigo-500/50" />
         </Field>
         <Field
            label="Contexto"
            for="translationSettingsCtx"
            class="min-w-0"
            help="Tokens que el modelo ve a la vez (prompt + texto + respuesta). Más contexto usa más memoria."
         >
            <input id="translationSettingsCtx" type="number" bind:value={settings.nCtx} min="512" step="512" class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-center text-sm text-white outline-none transition-colors focus:border-indigo-500/50" />
         </Field>
         <Field
            label="Temperatura"
            for="translationSettingsTemp"
            class="min-w-0"
            help="Cuánto varía la respuesta. Valores bajos (0,1–0,4) dan traducciones más fieles y estables."
         >
            <input
               id="translationSettingsTemp"
               type="number"
               bind:value={settings.temperature}
               min="0"
               max="2"
               step="0.1"
               class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-center text-sm text-white outline-none transition-colors focus:border-indigo-500/50"
            />
         </Field>
      </div>
   </div>
{/if}
