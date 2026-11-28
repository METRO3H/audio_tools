import { render, screen, cleanup, fireEvent } from "@testing-library/svelte";
import { tick } from "svelte";
import { vi, describe, it, expect, beforeEach, afterEach } from "vitest";

// Bridge falso: cualquier método sin configurar es un vi.fn() que devuelve undefined.
const bridge = vi.hoisted(() => {
   const fns = {};
   return new Proxy(fns, { get: (target, key) => (target[key] ??= vi.fn()) });
});
vi.mock("@shared/services/bridge.svelte.js", () => ({ bridge }));

import OptimizeImageView from "@optimize-image/OptimizeImageView.svelte";
import { appConfig } from "@shared/state/config.svelte.js";
import { progress } from "@shared/state/progress.svelte.js";

const PATHS = ["C:/Proj/images/cover.png", "C:/Proj/images/thumb.jpg"];

const flush = async () => {
   await tick();
   await Promise.resolve();
   await tick();
};
const settle = async (ms = 250) => {
   await vi.advanceTimersByTimeAsync(ms);
   await flush();
};

const item = (path, action, extra = {}) => {
   const name = path.split("/").pop();
   const stem = name.replace(/\.[^.]+$/, "");
   const output = action === "skip" ? path : `C:/Proj/images/${stem}_opt.jpg`;
   return {
      index: 0, name, path, size_bytes: 500_000, action, output,
      output_name: output.split("/").pop(), exists: false, ...extra,
   };
};

function planOf(...files) {
   return {
      max_bytes: 200 * 1024,
      to_optimize: files.filter((f) => f.action === "optimize").length,
      files: files.map((f, i) => ({ ...f, index: i })),
   };
}

const runButton = () => screen.getByRole("button", { name: "Optimizar imágenes" });
const maxKbInput = () => screen.getByLabelText("Peso máximo (kb)");
const summary = () => screen.getByTestId("optimize-summary").textContent;
const savedConfig = () => JSON.parse(localStorage.getItem("optimize_image_config"));

async function mount(saved) {
   cleanup();
   localStorage.clear();
   if (saved) localStorage.setItem("optimize_image_config", JSON.stringify(saved));
   render(OptimizeImageView, { props: { goHome: vi.fn() } });
   await flush();
}

async function pickFiles(paths = PATHS) {
   bridge.pick_files.mockResolvedValue(paths);
   bridge.get_file_info.mockImplementation(async (p) => ({ name: p.split("/").pop(), size_mb: 0.5, duration_seconds: 0 }));
   await fireEvent.click(screen.getByRole("button", { name: "Seleccionar manualmente" }));
   await flush();
   await flush();
}

beforeEach(async () => {
   vi.useFakeTimers();
   progress.reset();
   vi.resetAllMocks();
   appConfig.baseFolder = "C:/Proj";
   bridge.plan_optimize_image.mockImplementation(async (o) => planOf(...o.file_paths.map((p) => item(p, "optimize"))));
   await mount();
});
afterEach(() => {
   cleanup();
   vi.useRealTimers();
});

describe("OptimizeImageView: archivos", () => {
   it("al elegir la carpeta base lista ./images sin optimizar nada todavía", async () => {
      bridge.pick_folder.mockResolvedValue("C:/Nuevo");
      bridge.scan_images.mockResolvedValue({ files: PATHS, error: null });
      bridge.get_file_info.mockImplementation(async (p) => ({ name: p.split("/").pop(), size_mb: 1, duration_seconds: 0 }));

      await fireEvent.click(screen.getByText("C:/Proj").closest("button"));
      await flush();
      await flush();

      expect(bridge.scan_images).toHaveBeenCalledWith("C:/Nuevo");
      expect(bridge.scan_images_folder).not.toHaveBeenCalled(); // ese escaneo optimiza
      expect(screen.getByText("cover.png")).toBeTruthy();
      expect(screen.getByText("✓ 2 imagen(es) detectadas")).toBeTruthy();
   });

   it("sin ./images avisa en amarillo", async () => {
      bridge.pick_folder.mockResolvedValue("C:/Nuevo");
      bridge.scan_images.mockResolvedValue({ files: [], error: "No existe la carpeta ./images" });
      await fireEvent.click(screen.getByText("C:/Proj").closest("button"));
      await flush();
      await flush();
      expect(screen.getByTestId("file-list-hint").className).toContain("text-yellow-400");
   });

   it("la selección manual pide solo imágenes y abre en ./images", async () => {
      await pickFiles();
      expect(bridge.pick_files).toHaveBeenCalledWith(["*.jpg", "*.jpeg", "*.png", "*.webp"], "C:/Proj", "image");
   });
});

describe("OptimizeImageView: plan", () => {
   it("sin imágenes no se pide plan ni se puede ejecutar", async () => {
      await settle();
      expect(bridge.plan_optimize_image).not.toHaveBeenCalled();
      expect(runButton().disabled).toBe(true);
   });

   it("pide el plan con las rutas y el peso máximo (200 por defecto) y habilita el botón al llegar", async () => {
      await pickFiles();
      expect(runButton().disabled).toBe(true); // plan pendiente
      await settle();
      expect(bridge.plan_optimize_image).toHaveBeenCalledExactlyOnceWith({ file_paths: PATHS, max_kb: 200 });
      expect(runButton().disabled).toBe(false);
   });

   it("resume qué pasará con cada imagen", async () => {
      bridge.plan_optimize_image.mockResolvedValue(
         planOf(item(PATHS[0], "optimize"), item(PATHS[1], "skip"), item("C:/Proj/images/x.webp", "reuse")),
      );
      await pickFiles([...PATHS, "C:/Proj/images/x.webp"]);
      await settle();
      expect(summary()).toBe("1 se optimizará(n) · 1 ya tiene(n) versión optimizada · 1 ya cumple(n) el límite");
   });

   it("si todas ya cumplen el límite, no hay nada que ejecutar", async () => {
      bridge.plan_optimize_image.mockImplementation(async (o) => planOf(...o.file_paths.map((p) => item(p, "skip"))));
      await pickFiles();
      await settle();
      expect(screen.getByText("No hay nada que optimizar.")).toBeTruthy();
      expect(runButton().disabled).toBe(true);
   });

   it("avisa de los _opt.jpg que se sobrescribirán", async () => {
      bridge.plan_optimize_image.mockResolvedValue(planOf(item(PATHS[0], "optimize", { exists: true })));
      await pickFiles([PATHS[0]]);
      await settle();
      expect(screen.getByText("Se sobrescribirá: cover_opt.jpg")).toBeTruthy();
   });

   it("un error del plan se muestra y bloquea la ejecución", async () => {
      bridge.plan_optimize_image.mockResolvedValue({ error: "«a.png» y «a.webp» darían la misma imagen" });
      await pickFiles();
      await settle();
      expect(screen.getByRole("alert").textContent).toContain("darían la misma imagen");
      expect(runButton().disabled).toBe(true);
   });
});

describe("OptimizeImageView: peso máximo", () => {
   it("se recuerda y viaja en las opciones", async () => {
      await mount({ maxKb: 500 });
      expect(maxKbInput().value).toBe("500");
      await pickFiles();
      await settle();
      expect(bridge.plan_optimize_image.mock.calls[0][0].max_kb).toBe(500);

      await fireEvent.input(maxKbInput(), { target: { value: "300" } });
      await settle();
      expect(savedConfig().maxKb).toBe(300);
      expect(bridge.plan_optimize_image.mock.calls.at(-1)[0].max_kb).toBe(300);
   });

   it.each([["10"], ["20000"], [""], ["2.5"]])("un valor inválido (%s) avisa y no planifica", async (value) => {
      await pickFiles();
      await settle();
      bridge.plan_optimize_image.mockClear();

      await fireEvent.input(maxKbInput(), { target: { value } });
      await settle();

      expect(screen.getByRole("alert").textContent).toContain("entre 20 y 10240");
      expect(bridge.plan_optimize_image).not.toHaveBeenCalled();
      expect(runButton().disabled).toBe(true);
   });

   it("los límites del rango son válidos", async () => {
      await pickFiles();
      for (const value of ["20", "10240"]) {
         await fireEvent.input(maxKbInput(), { target: { value } });
         await settle();
         expect(screen.queryByRole("alert")).toBeNull();
         expect(bridge.plan_optimize_image.mock.calls.at(-1)[0].max_kb).toBe(Number(value));
      }
   });
});

describe("OptimizeImageView: ejecución", () => {
   it("ejecuta con las opciones del plan más un job_id y muestra la pantalla de proceso", async () => {
      await pickFiles();
      await settle();
      await fireEvent.click(runButton());
      await flush();

      expect(bridge.run_optimize_image).toHaveBeenCalledTimes(1);
      const sent = bridge.run_optimize_image.mock.calls[0][0];
      expect(sent).toMatchObject({ file_paths: PATHS, max_kb: 200 });
      expect(typeof sent.job_id).toBe("string");
      expect(sent.job_id).toBe(progress.jobId);
      expect(screen.queryByRole("button", { name: "Optimizar imágenes" })).toBeNull();
      expect(screen.getByText("cover.png")).toBeTruthy();
   });

   it("no ejecuta mientras otra tool está corriendo", async () => {
      await pickFiles();
      await settle();
      progress.running = true;
      await flush();
      expect(runButton().disabled).toBe(true);
   });
});
