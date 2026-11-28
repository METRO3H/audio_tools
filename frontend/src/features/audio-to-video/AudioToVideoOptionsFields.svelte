<script>
   /**
    * AudioToVideoOptionsFields.svelte
    * ─────────────────────────────────
    * Los campos de codificación de Audio→Video (encoder, FPS y el modal de opciones adicionales:
    * calidad, preset, resolución y audio). Lo usan la vista de la tool y los pasos del Pipeline; no
    * sabe de archivos, imagen, planes ni ejecución.
    *
    * Props:
    *   cfg          el objeto que se edita (ver audioToVideoOptions.js::A2V_DEFAULT_CFG)
    *   caps         appConfig.videoEncoding
    *   available    encoders de esta PC ({ cpu: true, nvidia: bool, ... })
    *   detecting    true mientras se detectan los encoders
    *   detectError  mensaje si la detección falló
    *   hasImage     con imagen de fondo fija la resolución no aplica (se oculta)
    *   showModeSelector  muestra el selector "Imagen fija | Slideshow" (la vista de la tool lo pone
    *                junto a sus imágenes y pasa false)
    */

   import Spinner from "@shared/ui/Spinner.svelte";
   import Field from "@shared/ui/Field.svelte";
   import Select from "@shared/ui/Select.svelte";
   import Modal from "@shared/ui/Modal.svelte";
   import SegmentedControl from "@shared/ui/SegmentedControl.svelte";
   import SwitchField from "@shared/ui/SwitchField.svelte";
   import { BACKGROUND_MODES, FIT_OPTIONS, resolveAudioToVideo } from "./audioToVideoOptions.js";

   let {
      cfg,
      caps,
      available = { cpu: true },
      detecting = false,
      detectError = "",
      hasImage = false,
      showModeSelector = true,
   } = $props();

   const eff = $derived(resolveAudioToVideo(cfg, caps, { available, detecting }));

   let showAdditionalOptions = $state(false);
</script>

{#if showModeSelector}
   <Field label="Fondo" help="Imagen fija: una imagen quieta (o negro). Slideshow: varias imágenes que pasan con un fundido y un movimiento sutil.">
      <SegmentedControl label="Fondo" size="sm" fill value={cfg.backgroundMode} options={BACKGROUND_MODES} onchange={(m) => (cfg.backgroundMode = m)} />
   </Field>
{/if}

{#if eff.slideshow}
   <div class="grid grid-cols-1 gap-4 sm:grid-cols-3">
      <Field label="Segundos por imagen" for="a2v-slide-seconds" class="min-w-0" help="Cuánto se ve cada imagen. Las imágenes se repiten en ciclo hasta cubrir el audio.">
         <input id="a2v-slide-seconds" type="number" min="3" max="600" step="1" bind:value={cfg.slideSeconds}
            class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-center text-sm text-white outline-none focus:border-indigo-500/50" />
      </Field>
      <Field label="Fundido (s)" for="a2v-transition" class="min-w-0" help="Duración de la transición suave entre una imagen y la siguiente.">
         <input id="a2v-transition" type="number" min="0.5" max="10" step="0.5" bind:value={cfg.transitionSeconds}
            class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-center text-sm text-white outline-none focus:border-indigo-500/50" />
      </Field>
      <Field label="Encaje" for="a2v-fit" class="min-w-0" help="Imagen completa sobre un fondo difuminado de sí misma, o recortada para llenar el cuadro.">
         <Select id="a2v-fit" value={eff.fit} options={FIT_OPTIONS} onchange={(v) => (cfg.fit = v)} />
      </Field>
   </div>
   <SwitchField
      checked={eff.motion}
      onchange={(v) => (cfg.motion = v)}
      label="Movimiento sutil"
      help="Un zoom lento con un leve desplazamiento mientras se ve cada imagen (cambia de dirección en cada una)."
   />
   <!-- Línea reservada: el aviso aparece al escribir sin empujar lo de abajo. -->
   <span class="min-h-4 truncate text-xs text-red-400" role={eff.slideshowProblem ? "alert" : undefined} title={eff.slideshowProblem || undefined}>
      {eff.slideshowProblem}
   </span>
{/if}

<!-- Codificación -->
<div class="flex flex-col gap-4 border-t border-white/5 pt-4">
   <Field label="Encoder" help="Las opciones por GPU (NVIDIA, AMD, Intel) son mucho más rápidas; solo se habilitan las que esta PC tiene. CPU funciona siempre.">
      <SegmentedControl
         label="Encoder"
         size="sm"
         wrap
         value={eff.encoder}
         options={caps.encoders.map((e) => ({ value: e.id, label: e.label, disabled: !eff.isAvailable(e.id) }))}
         onchange={(id) => (cfg.encoder = id)}
      />
      <!-- Línea reservada para "Detectando..." o el error: que aparezcan o se vayan no mueve nada. -->
      <span class="flex min-h-4 items-center gap-2 truncate text-xs" title={detectError || undefined}>
         {#if detecting}
            <Spinner size={12} color="text-white/30" duration="1s" />
            <span class="text-white/20">Detectando...</span>
         {:else if detectError}
            <span role="alert" class="truncate text-yellow-400">{detectError}</span>
         {/if}
      </span>
   </Field>

   <Field label="FPS" help="Cuadros por segundo del video. Con una imagen fija, 1 fps basta y genera archivos más chicos; el slideshow necesita 24 o más.">
      <SegmentedControl
         label="FPS"
         size="sm"
         value={eff.fps}
         options={eff.fpsOptions.map((f) => ({ value: f, label: String(f) }))}
         onchange={(f) => (eff.slideshow ? (cfg.slideFps = f) : (cfg.fps = f))}
      />
   </Field>
</div>

<button
   type="button"
   class="self-start text-xs text-white/40 transition-colors hover:text-white/70"
   onclick={() => (showAdditionalOptions = true)}
>
   Opciones adicionales
</button>

{#if showAdditionalOptions}
   <Modal
      onClose={() => (showAdditionalOptions = false)}
      size="xl"
      height="max-85"
      labelledby="a2v-options-title"
      class="gap-5 overflow-y-auto"
   >
      <header class="flex shrink-0 items-center justify-between gap-3">
         <div class="flex flex-col gap-1">
            <h2 id="a2v-options-title" class="text-sm font-semibold text-white">Opciones adicionales</h2>
            <p class="text-xs text-white/35">Calidad, velocidad y audio del video.</p>
         </div>
         <button
            type="button"
            class="rounded-md px-2 py-1 text-white/40 transition-colors hover:text-white"
            aria-label="Cerrar"
            onclick={() => (showAdditionalOptions = false)}
         >
            ✕
         </button>
      </header>

      <Field label="Calidad (CRF)" for="crf" help="Menor es mejor calidad y archivo más grande. 23 es un buen equilibrio.">
         <input
            id="crf"
            type="range"
            value={eff.crf}
            oninput={(e) => (cfg.crf = Number(e.currentTarget.value))}
            min={caps.quality_range[0]}
            max={caps.quality_range[1]}
            step="1"
            class="w-full accent-indigo-500"
         />
         <div class="flex justify-between text-xs text-white/20">
            <span>{caps.quality_range[0]} (mejor)</span>
            <span class="text-white/50">{eff.crf}</span>
            <span>{caps.quality_range[1]} (peor)</span>
         </div>
      </Field>

      <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
         <Field label="Preset" for="a2v-preset" class="min-w-0" help="Velocidad de codificación del encoder elegido. Más lento comprime mejor.">
            <Select id="a2v-preset" value={eff.preset} options={eff.presetOptions} onchange={(p) => (cfg.preset = p)} />
         </Field>

         {#if eff.slideshow || !hasImage}
            <Field
               label={eff.slideshow ? "Resolución" : "Resolución (fondo negro)"}
               for="a2v-resolution"
               class="min-w-0"
               help={eff.slideshow ? "Tamaño del video del slideshow." : "Solo aplica sin imagen: con imagen se usa su tamaño."}
            >
               <Select
                  id="a2v-resolution"
                  value={eff.resolution}
                  options={caps.resolutions.map((r) => ({ value: r, label: r.replace("x", "×") }))}
                  onchange={(r) => (eff.slideshow ? (cfg.slideResolution = r) : (cfg.resolution = r))}
               />
            </Field>
         {/if}
      </div>

      <Field label="Audio" help="Copy mantiene el audio original sin pérdida; AAC lo recodifica (útil si el original no es compatible con MP4).">
         <SegmentedControl
            label="Audio"
            size="sm"
            fill
            value={cfg.copyAudio}
            options={[
               { value: true, label: "Copy (sin re-encodear)" },
               { value: false, label: "AAC 192k" },
            ]}
            onchange={(copy) => (cfg.copyAudio = copy)}
         />
      </Field>

      <footer class="flex justify-end border-t border-white/5 pt-3">
         <button
            type="button"
            class="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-indigo-500"
            onclick={() => (showAdditionalOptions = false)}
         >
            Listo
         </button>
      </footer>
   </Modal>
{/if}
