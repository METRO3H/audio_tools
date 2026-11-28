import { describe, it, expect, beforeEach } from "vitest";
import { progress } from "@shared/state/progress.svelte.js";

const emit = (name, detail) => window.dispatchEvent(new CustomEvent(name, { detail }));

beforeEach(() => {
   progress.reset();
   progress.jobId = "J1";
   progress.running = true;
});

describe("progress store: eventos del job actual", () => {
   it("start fija el total y el instante de inicio", () => {
      emit("audiotools:start", { job_id: "J1", tool: "diverge", total: 4 });
      expect(progress.total).toBe(4);
      expect(progress.startTime).toBeTruthy();
   });

   it("log y progress se aplican", () => {
      emit("audiotools:log", { job_id: "J1", message: "hola" });
      emit("audiotools:progress", { job_id: "J1", value: 0.25, file_index: 1, file_progress: 0.5, completed: 1, total: 4 });
      expect([...progress.logs]).toEqual(["hola"]);
      expect(progress.value).toBe(0.25);
      expect(progress.fileIndex).toBe(1);
      expect(progress.completed).toBe(1);
   });

   it("done con éxito: running=false, success=true, value=1, sin error ni cancelled", () => {
      emit("audiotools:done", { job_id: "J1", success: true, cancelled: false });
      expect(progress.running).toBe(false);
      expect(progress.success).toBe(true);
      expect(progress.value).toBe(1);
      expect(progress.error).toBeNull();
      expect(progress.cancelled).toBe(false);
   });

   it("done con error: success=false y mensaje en progress.error", () => {
      emit("audiotools:done", { job_id: "J1", success: false, cancelled: false, error: "No se pudo leer la duración" });
      expect(progress.success).toBe(false);
      expect(progress.error).toBe("No se pudo leer la duración");
      expect(progress.cancelled).toBe(false);
   });

   it("done cancelado: success=false, cancelled=true y sin error", () => {
      emit("audiotools:done", { job_id: "J1", success: false, cancelled: true });
      expect(progress.success).toBe(false);
      expect(progress.cancelled).toBe(true);
      expect(progress.error).toBeNull();
   });
});

describe("progress store: aviso (warning)", () => {
   it("un done con warning lo guarda, sin ser un error", () => {
      emit("audiotools:done", { job_id: "J1", success: true, cancelled: false, warning: "No se pudieron incrustar los capítulos" });
      expect(progress.success).toBe(true);
      expect(progress.warning).toBe("No se pudieron incrustar los capítulos");
      expect(progress.error).toBeNull();
   });

   it("un done sin warning lo deja en null", () => {
      emit("audiotools:done", { job_id: "J1", success: true });
      expect(progress.warning).toBeNull();
   });

   it("reset() lo limpia", () => {
      emit("audiotools:done", { job_id: "J1", success: true, warning: "algo" });
      progress.reset();
      expect(progress.warning).toBeNull();
   });

   it("el warning de OTRO job se descarta", () => {
      emit("audiotools:done", { job_id: "otro", success: true, warning: "viejo" });
      expect(progress.warning).toBeNull();
      expect(progress.running).toBe(true);
   });
});

describe("progress store: eventos de otro job", () => {
   it("se descartan log, progress y done", () => {
      emit("audiotools:log", { job_id: "otro", message: "rezagado" });
      emit("audiotools:progress", { job_id: "otro", value: 0.9, completed: 3, total: 4 });
      emit("audiotools:done", { job_id: "otro", success: false, cancelled: true, error: "viejo" });
      expect(progress.logs.length).toBe(0);
      expect(progress.value).toBe(0);
      expect(progress.running).toBe(true);
      expect(progress.success).toBeNull();
      expect(progress.error).toBeNull();
      expect(progress.cancelled).toBe(false);
   });

   it("con jobId=null (tras reset) un evento que trae job_id también se descarta", () => {
      progress.reset();
      progress.running = true;
      emit("audiotools:done", { job_id: "J1", success: false });
      expect(progress.running).toBe(true);
      expect(progress.success).toBeNull();
   });
});

describe("progress store: tools sin migrar (sin job_id)", () => {
   beforeEach(() => {
      progress.jobId = null;
   });

   it("log, progress y done se siguen aceptando", () => {
      emit("audiotools:log", { message: "legacy" });
      emit("audiotools:progress", { value: 0.5, file_index: 0, completed: 0, total: 2 });
      expect([...progress.logs]).toEqual(["legacy"]);
      expect(progress.value).toBe(0.5);
      emit("audiotools:done", { success: false });
      expect(progress.running).toBe(false);
      expect(progress.success).toBe(false);
      expect(progress.cancelled).toBe(false);
   });

   it("done con cancelled:true (transcripción/traducción) también se refleja", () => {
      emit("audiotools:done", { success: false, cancelled: true });
      expect(progress.cancelled).toBe(true);
   });
});

describe("progress.reset()", () => {
   it("limpia job_id, error y cancelled", () => {
      emit("audiotools:done", { job_id: "J1", success: false, cancelled: true, error: "x" });
      progress.reset();
      expect(progress.jobId).toBeNull();
      expect(progress.error).toBeNull();
      expect(progress.cancelled).toBe(false);
      expect(progress.success).toBeNull();
      expect(progress.running).toBe(false);
   });
});

describe("progress store: logs por archivo", () => {
   const fileLog = (detail) => window.dispatchEvent(new CustomEvent("audiotools:transcribe:file_log", { detail }));

   beforeEach(() => {
      progress.reset();
      progress.jobId = "J1";
   });

   it("acumula los mensajes de cada archivo por su índice", () => {
      fileLog({ job_id: "J1", file_index: 0, message: "a" });
      fileLog({ job_id: "J1", file_index: 1, message: "b" });
      fileLog({ job_id: "J1", file_index: 0, message: "c" });
      expect(progress.fileLogs).toEqual({ 0: ["a", "c"], 1: ["b"] });
   });

   it("descarta los de otro job (un job cancelado que sigue hablando)", () => {
      fileLog({ job_id: "OTRO", file_index: 0, message: "viejo" });
      expect(progress.fileLogs).toEqual({});
   });

   it("ignora un índice inválido", () => {
      fileLog({ job_id: "J1", file_index: -1, message: "x" });
      fileLog({ job_id: "J1", file_index: "0", message: "x" });
      fileLog({ job_id: "J1", message: "x" });
      expect(progress.fileLogs).toEqual({});
   });

   it("reset() los limpia", () => {
      fileLog({ job_id: "J1", file_index: 0, message: "a" });
      progress.reset();
      expect(progress.fileLogs).toEqual({});
   });
});


describe("progress store: audiotools:file", () => {
   it("registra cada archivo en su índice con su estado", () => {
      emit("audiotools:file", { job_id: "J1", index: 1, done: false, started_at: 10 });
      emit("audiotools:file", { job_id: "J1", index: 0, done: true, elapsed: 3 });
      expect(progress.files[0]).toEqual({ index: 0, done: true });
      expect(progress.files[1]).toEqual({ index: 1, done: false });
   });

   it("un evento posterior del mismo índice lo reemplaza", () => {
      emit("audiotools:file", { job_id: "J1", index: 0, done: false });
      emit("audiotools:file", { job_id: "J1", index: 0, done: true });
      expect(progress.files).toEqual([{ index: 0, done: true }]);
   });

   it("se descarta si es de otro job", () => {
      emit("audiotools:file", { job_id: "otro", index: 0, done: true });
      expect(progress.files).toEqual([]);
   });

   it("se descarta si no hay nada corriendo", () => {
      progress.running = false;
      emit("audiotools:file", { job_id: "J1", index: 0, done: true });
      expect(progress.files).toEqual([]);
   });
});

describe("progress store: ramas de start, progress y done", () => {
   it("un start de otro job no toca total ni startTime", () => {
      emit("audiotools:start", { job_id: "otro", total: 9 });
      expect(progress.total).toBe(0);
      expect(progress.startTime).toBeNull();
   });

   it("start fija startTime con la hora actual y no lo pisa en un segundo start", () => {
      const now = Date.now();
      emit("audiotools:start", { job_id: "J1", total: 2 });
      const first = progress.startTime;
      expect(typeof first).toBe("number");
      expect(first).toBeGreaterThanOrEqual(now);
      progress.startTime = 1234;
      emit("audiotools:start", { job_id: "J1" });
      expect(progress.startTime).toBe(1234);
      expect(progress.total).toBe(2);
   });

   it("progress con running=false se ignora", () => {
      progress.running = false;
      emit("audiotools:progress", { job_id: "J1", value: 0.7 });
      expect(progress.value).toBe(0);
   });

   it("done fallido conserva el value que llevaba", () => {
      emit("audiotools:progress", { job_id: "J1", value: 0.4 });
      emit("audiotools:done", { job_id: "J1", success: false, error: "x" });
      expect(progress.value).toBe(0.4);
   });

   it("done usa el elapsed del backend, redondeado", () => {
      progress.startTime = Date.now() - 50_000;
      emit("audiotools:done", { job_id: "J1", success: true, elapsed: 12.6 });
      expect(progress.elapsed).toBe(13);
   });

   it("done sin elapsed lo calcula desde startTime en segundos", () => {
      progress.startTime = Date.now() - 42_000;
      emit("audiotools:done", { job_id: "J1", success: true });
      expect(progress.elapsed).toBe(42);
   });

   it("done sin elapsed ni startTime deja elapsed en 0", () => {
      emit("audiotools:done", { job_id: "J1", success: true });
      expect(progress.elapsed).toBe(0);
   });
});

describe("progress store: paso previo compartido (clip del slideshow)", () => {
   const start = () => emit("audiotools:start", { job_id: "J1", tool: "audio_to_video", total: 2, prepare: "Clip" });
   const step = (extra) =>
      emit("audiotools:progress", { job_id: "J1", value: 0.4, file_index: 0, file_progress: 0, completed: 0, total: 2, ...extra });

   it("start con prepare lo registra en 0 y deja los archivos esperando", () => {
      start();
      expect(progress.prepare).toEqual({ label: "Clip", value: 0 });
      expect(progress.preparing).toBe(true);
   });

   it("prepare_progress lo avanza; un progress sin él lo da por terminado", () => {
      start();
      step({ prepare_progress: 0.5 });
      expect(progress.prepare.value).toBe(0.5);
      expect(progress.preparing).toBe(true);
      step({});
      expect(progress.prepare.value).toBe(1);
      expect(progress.preparing).toBe(false);
   });

   it("un done con éxito lo completa; un job sin prepare no lo tiene", () => {
      start();
      emit("audiotools:done", { job_id: "J1", success: true, cancelled: false });
      expect(progress.prepare.value).toBe(1);
      progress.reset();
      progress.jobId = "J1";
      progress.running = true;
      emit("audiotools:start", { job_id: "J1", tool: "diverge", total: 2 });
      expect(progress.prepare).toBeNull();
      expect(progress.preparing).toBe(false);
   });
});
