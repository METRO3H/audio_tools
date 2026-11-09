import { describe, it, expect } from "vitest";
import { basename, folderName, formatDuration, formatElapsed } from "@shared/utils.js";

describe("basename / folderName", () => {
   it("toma el último segmento con separador de Windows", () => {
      expect(basename("C:\\media\\show\\ep01.mkv")).toBe("ep01.mkv");
      expect(folderName("C:\\media\\show")).toBe("show");
   });

   it("acepta también '/' y rutas mixtas", () => {
      expect(basename("/c/media/ep01.mkv")).toBe("ep01.mkv");
      expect(basename("C:\\media/sub\\ep02.mp3")).toBe("ep02.mp3");
   });

   it("con null o undefined devuelve cadena vacía", () => {
      expect(basename(undefined)).toBe("");
      expect(basename(null)).toBe("");
      expect(folderName(undefined)).toBe("");
   });

   it("sin separador devuelve la cadena tal cual", () => {
      expect(basename("solo.srt")).toBe("solo.srt");
   });
});

describe("formatDuration", () => {
   it("menos de una hora: m:ss con segundos rellenados", () => {
      expect(formatDuration(0)).toBe("0:00");
      expect(formatDuration(65)).toBe("1:05");
      expect(formatDuration(599)).toBe("9:59");
   });

   it("con horas: h:mm:ss con minutos y segundos rellenados", () => {
      expect(formatDuration(3600)).toBe("1:00:00");
      expect(formatDuration(3600 + 5 * 60 + 7)).toBe("1:05:07");
      expect(formatDuration(2 * 3600 + 59 * 60 + 59)).toBe("2:59:59");
   });

   it("trunca los decimales en vez de redondear", () => {
      expect(formatDuration(59.9)).toBe("0:59");
      expect(formatDuration(3599.99)).toBe("59:59");
   });
});

describe("formatElapsed", () => {
   it("0 o vacío devuelve cadena vacía", () => {
      expect(formatElapsed(0)).toBe("");
      expect(formatElapsed(undefined)).toBe("");
      expect(formatElapsed(null)).toBe("");
   });

   it("menos de un minuto: solo segundos", () => {
      expect(formatElapsed(1)).toBe("1s");
      expect(formatElapsed(59)).toBe("59s");
   });

   it("un minuto o más: Xm Ys", () => {
      expect(formatElapsed(60)).toBe("1m 0s");
      expect(formatElapsed(125)).toBe("2m 5s");
   });
});
