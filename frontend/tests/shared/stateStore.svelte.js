// Un objeto $state para los tests: los componentes que editan un store externo lo hacen sobre un
// proxy reactivo (un objeto plano pasado como prop se copiaría y el test no vería los cambios).
export function makeStore(initial) {
   const store = $state(initial);
   return store;
}
