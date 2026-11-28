<script>
   /**
    * ToolRow.svelte
    * ───────────────
    * Fila clickeable de un menú de herramientas (la pantalla de inicio, el menú de Translate).
    * Va dentro de un <li>; el borde y la separación entre filas los pone la lista.
    *
    * Props:
    *   title       string   — nombre de la herramienta
    *   description string   — qué hace, en una línea
    *   icon        string   — emoji opcional (decorativo, oculto a lectores de pantalla)
    *   onclick     function — callback al hacer click
    */

   let { title, description, icon = undefined, onclick } = $props();
</script>

<button
   class="group relative flex w-full cursor-pointer items-center gap-4 px-4 py-3.5 text-left
      transition-colors hover:bg-white/[0.04] focus-visible:bg-white/[0.04]
      focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset
      focus-visible:ring-indigo-500"
   {onclick}
>
   <!-- Marca de la fila activa: aparece con hover o foco de teclado -->
   <span
      aria-hidden="true"
      class="absolute inset-y-2.5 left-0 w-0.5 rounded-full bg-indigo-500 opacity-0
         transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100
         motion-reduce:transition-none"
   ></span>

   {#if icon}
      <span
         aria-hidden="true"
         class="flex size-9 shrink-0 items-center justify-center rounded-lg bg-white/5 text-lg"
      >
         {icon}
      </span>
   {/if}

   <span class="flex min-w-0 flex-1 flex-col gap-0.5 sm:flex-row sm:items-baseline sm:gap-4">
      <span class="text-sm font-semibold text-white sm:w-36 sm:shrink-0">{title}</span>
      <span class="text-sm leading-snug text-white/50 group-hover:text-white/65">
         {description}
      </span>
   </span>
</button>
