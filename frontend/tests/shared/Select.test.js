import { render, screen, cleanup, fireEvent } from "@testing-library/svelte";
import { vi, describe, it, expect, afterEach } from "vitest";

import Select from "@shared/ui/Select.svelte";

afterEach(cleanup);

const values = (select) => [...select.options].map((o) => [o.value, o.textContent]);

describe("Select", () => {
   it("acepta valores sueltos como su propia etiqueta y objetos { value, label }", () => {
      render(Select, { label: "Formato", value: "mp3", options: ["mp3", { value: "m4b", label: ".m4b" }] });
      expect(values(screen.getByRole("combobox", { name: "Formato" }))).toEqual([
         ["mp3", "mp3"],
         ["m4b", ".m4b"],
      ]);
   });

   it("muestra elegido el valor dado, también si es un número", () => {
      render(Select, { label: "Beam", value: 5, options: [1, 5, 10] });
      expect(screen.getByRole("combobox", { name: "Beam" }).value).toBe("5");
   });

   it("al cambiar avisa con el valor elegido", async () => {
      const onchange = vi.fn();
      render(Select, { label: "Preset", value: "fast", options: ["fast", "slow"], onchange });
      await fireEvent.change(screen.getByRole("combobox", { name: "Preset" }), { target: { value: "slow" } });
      expect(onchange).toHaveBeenCalledExactlyOnceWith("slow");
   });

   it("con `id` lo puede nombrar un <label for> y puede deshabilitarse", () => {
      render(Select, { id: "modelo", value: "", options: [{ value: "", label: "Sin modelos" }], disabled: true });
      const select = document.getElementById("modelo");
      expect(select.tagName).toBe("SELECT");
      expect(select.disabled).toBe(true);
   });
});
