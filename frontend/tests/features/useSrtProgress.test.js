import { render, cleanup } from "@testing-library/svelte";
import { tick } from "svelte";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";
import { progress } from "@shared/state/progress.svelte.js";
import UseSrtProgressHarness from "./UseSrtProgressHarness.svelte";

const emit = (name, detail) => window.dispatchEvent(new CustomEvent(name, { detail }));
const lines = (file_index, done, total, gDone, gTotal) =>
   emit("audiotools:translation:lines", {
      file_index,
      lines_done_file: done,
      lines_total_file: total,
      lines_done_global: gDone,
      lines_total_global: gTotal,
   });

let run;
async function mount(props = {}) {
   render(UseSrtProgressHarness, { props: { onready: (r) => (run = r), ...props } });
   await tick();
}

beforeEach(() => {
   vi.useFakeTimers();
   vi.setSystemTime(100_000); // 100 s
   progress.reset();
   progress.running = true;
});
afterEach(() => {
   cleanup();
   vi.useRealTimers();
   progress.reset();
});

describe("useSrtProgress: progreso por archivo", () => {
   it("fileProgress: anteriores completos, el actual por líneas y los siguientes sin dato", async () => {
      await mount();
      lines(1, 3, 12, 15, 40);
      expect(run.fileProgress(0)).toBe(1);
      expect(run.fileProgress(1)).toBe(0.25);
      expect(run.fileProgress(2)).toBeNull();
   });

   it("fileProgress del actual es null mientras no se conoce su total", async () => {
      await mount();
      lines(0, 0, 0, 0, 0);
      expect(run.fileProgress(0)).toBeNull();
   });

   it("isFileDone: solo los anteriores, o todos si el job terminó bien", async () => {
      await mount();
      lines(1, 0, 10, 10, 30);
      expect([0, 1, 2].map(run.isFileDone)).toEqual([true, false, false]);
      progress.success = true;
      expect([0, 1, 2].map(run.isFileDone)).toEqual([true, true, true]);
   });

   it("isFileActive exige job corriendo, índice actual y paso de bloques activo", async () => {
      await mount();
      lines(1, 0, 10, 10, 30);
      expect(run.isFileActive(1)).toBe(false);
      emit("audiotools:translation:step", { step: "blocks", status: "active" });
      expect(run.isFileActive(1)).toBe(true);
      expect(run.isFileActive(0)).toBe(false);
      progress.running = false;
      expect(run.isFileActive(1)).toBe(false);
   });

   it("globalPercent redondea (no trunca) y es 0 sin total", async () => {
      await mount();
      expect(run.globalPercent).toBe(0);
      lines(0, 2, 3, 2, 3);
      expect(run.globalPercent).toBe(67);
      lines(0, 1, 3, 1, 3);
      expect(run.globalPercent).toBe(33);
   });
});

describe("useSrtProgress: tiempos", () => {
   it("fileElapsed: null sin datos, en vivo con started_at y el final al terminar", async () => {
      await mount();
      expect(run.fileElapsed(0)).toBeNull();

      emit("audiotools:file", { index: 0, done: false, started_at: 95 });
      expect(run.fileElapsed(0)).toBe(5);

      await vi.advanceTimersByTimeAsync(3000); // el intervalo de 1 s refresca el reloj
      expect(run.fileElapsed(0)).toBe(8);

      emit("audiotools:file", { index: 0, done: true, elapsed: 7.5 });
      expect(run.fileElapsed(0)).toBe(7.5);
   });

   it("fileElapsed no es negativo si started_at viene adelantado", async () => {
      await mount();
      emit("audiotools:file", { index: 0, done: false, started_at: 130 });
      expect(run.fileElapsed(0)).toBe(0);
   });

   it("queueElapsedDisplay: en vivo desde queue_started y el del store al terminar", async () => {
      await mount();
      expect(run.queueElapsedDisplay).toBe(0);
      emit("audiotools:translation:queue_started", { started_at: 90 });
      expect(run.queueElapsedDisplay).toBe(10);

      progress.running = false;
      progress.success = true;
      progress.elapsed = 42;
      expect(run.queueElapsedDisplay).toBe(42);
   });
});

describe("useSrtProgress: pasos y pestañas", () => {
   it("un paso activo cambia de pestaña salvo que el usuario haya elegido una", async () => {
      await mount();
      emit("audiotools:translation:step", { step: "title", status: "active" });
      expect(run.activeTab).toBe("title");
      run.selectTab("work_info");
      emit("audiotools:translation:step", { step: "blocks", status: "active" });
      expect(run.activeTab).toBe("work_info");
      expect(run.stepStatus("blocks")).toBe("active");
   });

   it("al terminar con fallo, el paso activo queda cancelled; con éxito, done", async () => {
      await mount();
      emit("audiotools:translation:step", { step: "blocks", status: "active" });
      progress.running = false;
      progress.success = false;
      await tick();
      expect(run.stepStatus("blocks")).toBe("cancelled");
      expect(run.stepStatus("title")).toBe("pending");
   });

   it("al terminar con éxito, el paso activo queda done y cancelling vuelve a false", async () => {
      const onCancel = vi.fn();
      await mount({ onCancel });
      run.cancel();
      expect(run.cancelling).toBe(true);
      expect(onCancel).toHaveBeenCalledTimes(1);
      emit("audiotools:translation:step", { step: "title", status: "active" });
      progress.running = false;
      progress.success = true;
      await tick();
      expect(run.stepStatus("title")).toBe("done");
      expect(run.cancelling).toBe(false);
   });
});
