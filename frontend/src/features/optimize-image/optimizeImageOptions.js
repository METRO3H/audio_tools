// Opciones de Optimizar imagen. Mismo rango que core/models.py::OPTIMIZE_IMAGE_KB_RANGE (el backend
// lo vuelve a validar). Lo comparten la vista de la tool y los pasos del Pipeline.
export const OPTIMIZE_MIN_KB = 20;
export const OPTIMIZE_MAX_KB = 10240;
export const OPTIMIZE_DEFAULT_CFG = Object.freeze({ maxKb: 200 });

export function isValidMaxKb(value) {
   return Number.isInteger(value) && value >= OPTIMIZE_MIN_KB && value <= OPTIMIZE_MAX_KB;
}
