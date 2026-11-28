<script>
   import ViewHeader from "@shared/components/ViewHeader.svelte";
   import ToolCard from "@shared/components/ToolCard.svelte";
   import TranslateSrtView from "@translate/srt/TranslateSrtView.svelte";
   import TranslateChaptersView from "@translate/chapters/TranslateChaptersView.svelte";
   import TranslateFilenamesView from "@translate/filenames/TranslateFilenamesView.svelte";

   let { goHome } = $props();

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
   <TranslateSrtView goHome={backToMenu} />
{:else if activeSubTool === "chapters"}
   <TranslateChaptersView goHome={backToMenu} />
{:else if activeSubTool === "filenames"}
   <TranslateFilenamesView goHome={backToMenu} />
{:else}
   <div class="flex h-full flex-col">
      <ViewHeader title="Translate" {goHome} />

      <main class="flex-1 overflow-y-auto px-8 py-10">
         <div class="mx-auto flex max-w-3xl flex-col gap-3">
            <h2 class="px-1 text-xs font-medium text-white/40">¿Qué quieres traducir?</h2>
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
