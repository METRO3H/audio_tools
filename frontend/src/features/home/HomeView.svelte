<script>
   /**
    * HomeView.svelte
    * ────────────────
    * Pantalla de inicio. Lista las herramientas en dos grupos (las de FFmpeg y las que usan
    * modelos locales) y permite al usuario elegir con cuál trabajar.
    *
    * Props:
    *   navigate  function(view) — callback para cambiar de vista
    */

   import ToolCard from "@shared/components/ToolCard.svelte";
   import { appConfig } from "@shared/state/config.svelte.js";
   import { bridge } from "@shared/services/bridge.svelte.js";

   let { navigate } = $props();

   // ── Carpeta base ────────────────────────────────────────────────────────────

   async function pickBaseFolder() {
      const folder = await bridge.pick_folder();
      if (folder) appConfig.setBaseFolder(folder);
   }

   // ── Herramientas disponibles ────────────────────────────────────────────────
   // El `id` de cada tool es la vista a la que navega App.svelte: no cambiarlo.
   // `columns`: las del grupo en pantallas anchas (una por tool, así ninguna card queda sola en su fila).
   // El Pipeline va primero: es la entrada que encadena a todas las demás.

   const groups = [
      {
         id: "automation",
         title: "Automatización",
         columns: "sm:grid-cols-1",
         tools: [
            {
               id: "pipeline",
               title: "Pipeline",
               description: "Encadena varias tools sobre una carpeta: transcribir, traducir, video y subtítulos de una vez.",
               icon: "⛓️",
            },
         ],
      },
      {
         id: "media",
         title: "Audio y video",
         columns: "sm:grid-cols-3",
         tools: [
            {
               id: "merge",
               title: "Merge",
               description: "Une varios audios en un solo archivo con capítulos.",
               icon: "🔗",
            },
            {
               id: "diverge",
               title: "Diverge",
               description: "Divide un audio o video en partes, por duración o por capítulos.",
               icon: "✂️",
            },
            {
               id: "audio_to_video",
               title: "Audio → Video",
               description: "Convierte audios en video MP4 con una imagen de fondo.",
               icon: "🎬",
            },
         ],
      },
      {
         id: "image_subtitles",
         title: "Imagen y subtítulos",
         columns: "sm:grid-cols-2",
         tools: [
            {
               id: "optimize_image",
               title: "Optimizar imagen",
               description: "Reduce el peso de imágenes grandes para usarlas de fondo.",
               icon: "🖼️",
            },
            {
               id: "embed_subtitles",
               title: "Incrustar subtítulos",
               description: "Agrega subtítulos .srt a tus videos como pista soft, sin recodificar.",
               icon: "💬",
            },
         ],
      },
      {
         id: "models",
         title: "Transcripción y traducción",
         columns: "sm:grid-cols-2",
         tools: [
            {
               id: "transcribe",
               title: "Transcribe",
               description: "Genera subtítulos .srt con faster-whisper.",
               icon: "📝",
            },
            {
               id: "translate",
               title: "Translate",
               description: "Traduce subtítulos, capítulos y nombres de archivo con un LLM local.",
               icon: "🌐",
            },
         ],
      },
   ];
</script>

<div class="flex h-full flex-col">
   <header class="flex shrink-0 items-center justify-between gap-6 border-b border-white/5 px-8 py-5">
      <h1 class="text-lg font-semibold tracking-tight">Audio Tools</h1>

      <button
         class="flex min-w-0 cursor-pointer items-center gap-2 rounded-lg border border-white/10
            bg-white/5 px-3 py-1.5 text-xs transition-colors hover:border-white/20
            focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
         onclick={pickBaseFolder}
         title="Cambiar carpeta base"
      >
         <span aria-hidden="true">📁</span>
         <span class="shrink-0 text-white/40">Carpeta base</span>
         <span class="max-w-56 truncate text-white/70">
            {appConfig.baseFolder || "Sin seleccionar"}
         </span>
      </button>
   </header>

   <main class="flex-1 overflow-y-auto px-8 py-10">
      <div class="mx-auto flex max-w-3xl flex-col gap-8">
         {#each groups as group (group.id)}
            <section class="flex flex-col gap-3" aria-labelledby="home-group-{group.id}">
               <h2 id="home-group-{group.id}" class="px-1 text-xs font-medium text-white/40">
                  {group.title}
               </h2>
               <ul class="grid grid-cols-1 gap-3 {group.columns}">
                  {#each group.tools as tool (tool.id)}
                     <li>
                        <ToolCard
                           title={tool.title}
                           description={tool.description}
                           icon={tool.icon}
                           onclick={() => navigate(tool.id)}
                        />
                     </li>
                  {/each}
               </ul>
            </section>
         {/each}
      </div>
   </main>
</div>
