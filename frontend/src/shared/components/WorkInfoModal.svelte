<script>
   /**
    * WorkInfoModal.svelte
    * ─────────────────────
    * El modal "Info" de las tres tools de Translate: lo que se sabe de la obra (info del publisher
    * y, en .srt, el título) y, en otra pestaña, el prompt EXTRACTOR que convierte ese texto en work
    * info. El extractor es un único archivo compartido por las tres tools, así que se puede editar
    * desde cualquiera (antes solo desde .srt, aunque afectaba a todas).
    *
    *   <WorkInfoModal {assets} bind:publisherInfo withTitle bind:title onClose={…} />   // .srt
    *   <WorkInfoModal {assets} bind:publisherInfo onClose={…} />              // capítulos, nombres
    *
    * Props:
    *   assets          lo que devuelve useTranslationAssets (workInfoPrompt y su guardado)
    *   publisherInfo   $bindable: ficha / descripción de la obra
    *   withTitle       muestra el campo de título original (solo .srt lo usa)
    *   title           $bindable: título original
    *   placeholder     texto de ayuda del campo de info
    *   onClose         () => void
    */

   import Modal from "@shared/ui/Modal.svelte";

   let {
      assets,
      publisherInfo = $bindable(""),
      withTitle = false,
      title = $bindable(""),
      placeholder = "Pega la descripción / ficha del trabajo",
      onClose,
   } = $props();

   const heading = $derived(withTitle ? "Título / info del publisher" : "Info del publisher");

   let tab = $state("info"); // "info" | "prompt"

   const tabClass = (active) =>
      `px-3 py-1.5 text-xs transition-colors ${active ? "text-white border-b-2 border-indigo-500" : "text-white/40 hover:text-white/70"}`;
</script>

<Modal {onClose} size="2xl" height="fixed-85" labelledby="work-info-title" class="gap-4">
   <header class="flex shrink-0 items-center justify-between">
      <h2 id="work-info-title" class="text-sm font-semibold text-white">{heading}</h2>
      <button class="text-white/30 transition-colors hover:text-white" aria-label="Cerrar" onclick={onClose}>✕</button>
   </header>

   <div role="tablist" class="flex shrink-0 gap-1 border-b border-white/5">
      <button role="tab" aria-selected={tab === "info"} class={tabClass(tab === "info")} onclick={() => (tab = "info")}>
         Info
      </button>
      <button role="tab" aria-selected={tab === "prompt"} class={tabClass(tab === "prompt")} onclick={() => (tab = "prompt")}>
         Prompt extractor{assets.workInfoPromptDirty ? " ·" : ""}
      </button>
   </div>

   <div class="min-h-0 flex-1 overflow-hidden">
      {#if tab === "info"}
         <div class="flex h-full flex-col gap-4">
            {#if withTitle}
               <div class="flex shrink-0 flex-col gap-1.5">
                  <label class="text-xs text-white/40" for="work-info-raw-title">Título original</label>
                  <input
                     id="work-info-raw-title"
                     type="text"
                     bind:value={title}
                     placeholder="Título en el idioma original"
                     class="w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-xs text-white outline-none transition-colors focus:border-indigo-500/50"
                  />
               </div>
            {/if}

            <div class="flex min-h-0 flex-1 flex-col gap-1.5">
               <label class="text-xs text-white/40" for="work-info-publisher">Info del publisher</label>
               <textarea
                  id="work-info-publisher"
                  bind:value={publisherInfo}
                  {placeholder}
                  class="min-h-0 flex-1 resize-none rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-xs text-white outline-none transition-colors focus:border-indigo-500/50"
               ></textarea>
            </div>
         </div>
      {:else}
         <div class="flex h-full flex-col gap-3">
            <div class="flex shrink-0 items-center justify-between gap-3">
               <p class="text-[11px] leading-relaxed text-white/35">
                  System prompt que se le manda al modelo para extraer la work info (speakers, tono, sinopsis,
                  glossary...) a partir de la info de arriba. Es uno solo para todos los idiomas y lo usan las tres
                  tools de traducción.
               </p>
               <button
                  class="shrink-0 rounded-md border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-white/40 transition-colors hover:text-white/80 disabled:opacity-30"
                  onclick={assets.saveWorkInfoPrompt}
                  disabled={!assets.workInfoPromptDirty}
               >
                  {assets.workInfoPromptDirty ? "Guardar" : "Guardado"}
               </button>
            </div>

            <textarea
               aria-label="Prompt extractor de work info"
               bind:value={assets.workInfoPrompt}
               spellcheck="false"
               class="min-h-0 flex-1 resize-none rounded-lg border border-white/10 bg-white/5 px-3 py-2 font-mono text-xs text-white/80 outline-none transition-colors focus:border-indigo-500/50"
            ></textarea>
         </div>
      {/if}
   </div>

   <footer class="flex shrink-0 justify-end border-t border-white/5 pt-3">
      <button
         class="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-indigo-500"
         onclick={onClose}
      >
         Listo
      </button>
   </footer>
</Modal>
