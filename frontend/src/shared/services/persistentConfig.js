/**
 * Almacenamiento de las preferencias de la interfaz (una clave por tool, un objeto JSON cada una).
 *
 * Dos capas:
 *   - localStorage: la caché de la sesión. Es lo que lee persisted() al montar una vista, de forma
 *     síncrona, y lo que usan los tests.
 *   - el backend (core/ui_state.py → user_data/ui_state.json): la copia que sobrevive al cerrar la
 *     app. Hace falta porque pywebview arranca WebView2 en modo privado y en un puerto al azar, así
 *     que localStorage empieza vacío en cada apertura.
 *
 * Al arrancar, appConfig.init() llama a loadFromBackend(): lo guardado en el archivo se vuelca en
 * localStorage ANTES de que se monte ninguna tool. Desde ahí, cada set() escribe en localStorage y
 * manda el valor al backend (solo si cambió). Si la carga inicial falla, no se manda nada: mejor no
 * guardar que pisar el archivo con valores por defecto.
 */

import { bridge } from "@shared/services/bridge.svelte.js";

let synced = false;
let seq = 0;
const lastSent = new Map(); // clave → JSON enviado (o cargado) por última vez

export const persistentConfig = {
   get(key, defaultValue = null) {
      try {
         const raw = localStorage.getItem(key);
         if (!raw) return defaultValue;
         return JSON.parse(raw);
      } catch {
         return defaultValue;
      }
   },

   set(key, value) {
      const json = JSON.stringify(value);
      try {
         localStorage.setItem(key, json);
      } catch {
         // localStorage lleno o no disponible: el backend sigue siendo la copia que vale
      }
      if (!synced || lastSent.get(key) === json) return;
      lastSent.set(key, json);
      // `seq` crece con cada envío: si dos guardados de la misma clave llegan desordenados al
      // backend, el viejo se descarta.
      Promise.resolve()
         .then(() => bridge.save_ui_state(key, value, ++seq))
         .catch(() => {
            // No se pudo guardar en disco: se reintenta en el próximo cambio de esa clave.
            lastSent.delete(key);
         });
   },

   /**
    * Trae del backend lo guardado en sesiones anteriores, lo vuelca en localStorage y habilita
    * el guardado en disco. Devuelve false si no se pudo cargar (y entonces no guarda en disco).
    */
   async loadFromBackend() {
      let state;
      try {
         state = await bridge.get_ui_state();
      } catch {
         return false;
      }
      if (!state || typeof state !== "object" || Array.isArray(state)) return false;
      for (const [key, value] of Object.entries(state)) {
         if (!value || typeof value !== "object") continue;
         const json = JSON.stringify(value);
         try {
            localStorage.setItem(key, json);
         } catch {
            // ignore
         }
         lastSent.set(key, json);
      }
      synced = true;
      return true;
   },

   /** Solo para tests: vuelve al estado inicial (sin sincronizar con el backend). */
   _resetForTests() {
      synced = false;
      seq = 0;
      lastSent.clear();
   },
};
