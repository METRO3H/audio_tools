<script>
   /**
    * TranslateView.svelte
    * ─────────────────────
    * Translate: primero dónde se ejecuta (esta PC o el mediador de la red), una sola vez para las
    * tres tools, y después el menú (.srt, capítulos, nombres de archivo). Cada tool recibe el mismo
    * `target`; desde cualquiera se puede volver a elegir el modo con "Cambiar modo".
    */

   import { bridge } from "@shared/services/bridge.svelte.js";
   import { useExecutionTarget } from "@shared/state/useExecutionTarget.svelte.js";
   import ExecutionModeGate from "@shared/components/ExecutionModeGate.svelte";
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import ToolCard from "@shared/components/ToolCard.svelte";
   import TranslateSrtView from "@translate/srt/TranslateSrtView.svelte";
   import TranslateChaptersView from "@translate/chapters/TranslateChaptersView.svelte";
   import TranslateFilenamesView from "@translate/filenames/TranslateFilenamesView.svelte";

   let { goHome } = $props();

   const target = useExecutionTarget({ check: () => bridge.check_remote_translation_server() });

   let activeSubTool = $state("menu"); // "menu" | "srt" | "chapters" | "filenames"

   const SUB_TOOLS = [
      {
         id: "srt",
         title: "Subtítulos .srt",
         description: "Traduce subtítulos completos, bloque por bloque, con work info y título.",
         icon: "📝",
      },
      {
         id: "chapters",
         title: "Capítulos",
         description: "Traduce los títulos de capítulo incrustados en un audio o video.",
         icon: "📑",
      },
      {
         id: "filenames",
         title: "Nombres de archivo",
         description: "Escanea una carpeta y renombra lo que no esté en inglés, con confirmación.",
         icon: "🏷️",
      },
   ];

   function backToMenu() {
      activeSubTool = "menu";
   }
</script>

{#if activeSubTool === "srt"}
   <TranslateSrtView goHome={backToMenu} {target} />
{:else if activeSubTool === "chapters"}
   <TranslateChaptersView goHome={backToMenu} {target} />
{:else if activeSubTool === "filenames"}
   <TranslateFilenamesView goHome={backToMenu} {target} />
{:else if target.mode === null}
   <ExecutionModeGate
      title="Translate"
      {goHome}
      {target}
      remoteTitle="Traducir en remoto"
      remoteDescription="Usa el server mediador de la red para traducir sin cargar el modelo en esta PC."
      localTitle="Traducir en esta PC"
      localDescription="Carga el modelo localmente, como siempre."
   />
{:else}
   <div class="flex h-full flex-col">
      <ViewHeader title={target.mode === "remote" ? "Translate (remoto)" : "Translate"} {goHome} />

      <main class="flex-1 overflow-y-auto px-8 py-10">
         <div class="mx-auto flex max-w-3xl flex-col gap-3">
            <div class="flex items-center justify-between px-1">
               <h2 class="text-xs font-medium text-white/40">¿Qué quieres traducir?</h2>
               <button class="text-xs text-white/30 transition-colors hover:text-white" onclick={target.change}>
                  Cambiar modo (local/remoto)
               </button>
            </div>
            <ul class="grid grid-cols-1 gap-3 sm:grid-cols-3">
               {#each SUB_TOOLS as tool (tool.id)}
                  <li>
                     <ToolCard
                        title={tool.title}
                        description={tool.description}
                        icon={tool.icon}
                        onclick={() => (activeSubTool = tool.id)}
                     />
                  </li>
               {/each}
            </ul>
         </div>
      </main>
   </div>
{/if}
