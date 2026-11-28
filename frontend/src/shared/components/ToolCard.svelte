<script>
   /**
    * ToolCard.svelte
    * ────────────────
    * Card clickeable de un menú de herramientas (la pantalla de inicio, el menú de Translate).
    * Va dentro de un <li> de una lista en grilla; ocupa todo el alto de su celda, así las cards de
    * una misma fila quedan parejas aunque las descripciones tengan distinto largo.
    *
    * Props:
    *   title       string   — nombre de la herramienta
    *   description string   — qué hace, en una o dos líneas
    *   icon        string   — emoji opcional (decorativo, oculto a lectores de pantalla)
    *   onclick     function — callback al hacer click
    */

   let { title, description, icon = undefined, onclick } = $props();
</script>

<button
   class="group flex h-full w-full flex-col gap-4 rounded-xl border border-white/10 bg-white/[0.03] p-5 text-left
      transition-colors hover:border-indigo-500/40 hover:bg-white/[0.05]
      focus-visible:border-indigo-500/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500
      motion-reduce:transition-none"
   {onclick}
>
   {#if icon}
      <span
         aria-hidden="true"
         class="flex size-10 shrink-0 items-center justify-center rounded-lg bg-white/5 text-xl
            transition-colors group-hover:bg-indigo-500/10"
      >
         {icon}
      </span>
   {/if}

   <span class="flex flex-col gap-1">
      <span class="text-sm font-semibold text-white">{title}</span>
      <span class="text-sm leading-snug text-white/50 group-hover:text-white/65">{description}</span>
   </span>
</button>
