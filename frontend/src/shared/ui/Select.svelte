<script>
   /**
    * Select.svelte
    * ──────────────
    * El dropdown estándar de la app (el estilo que estrenó Transcribe). Va dentro de un <Field>
    * con el mismo `id` en `for`, o con `label` si no tiene etiqueta visible.
    *
    *   <Field label="Modelo" for="transcribe-model">
    *      <Select id="transcribe-model" value={model} options={sizes} onchange={(v) => (cfg.model = v)} />
    *   </Field>
    *
    * Props:
    *   id        string   — id del <select> (para el <label for> del Field)
    *   value     any      — valor elegido (se compara con el `value` de cada opción)
    *   options   ({ value, label } | string | number)[] — las opciones; un valor suelto es su propia etiqueta
    *   onchange  (value: string) => void — recibe el valor como texto (el <select> no conserva tipos)
    *   label     string   — nombre accesible cuando no hay <label> visible
    *   disabled  boolean
    *   class     clases extra
    */

   let { id = undefined, value, options = [], onchange, label = undefined, disabled = false, class: className = "" } = $props();

   const normalized = $derived(
      options.map((o) => (typeof o === "object" && o !== null ? o : { value: o, label: String(o) })),
   );
</script>

<select
   {id}
   {value}
   {disabled}
   aria-label={label}
   onchange={(event) => onchange?.(event.currentTarget.value)}
   class="w-full rounded-lg border border-white/10 bg-zinc-900 px-3 py-2 text-sm text-white outline-none
      transition-colors focus:border-indigo-500/50 disabled:opacity-40 {className}"
>
   {#each normalized as option (option.value)}
      <option value={option.value} class="bg-zinc-900 text-white">{option.label}</option>
   {/each}
</select>
