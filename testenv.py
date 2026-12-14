"""Lo primero que importan las pruebas: aunque se ejecuten desde una terminal con administrador, se comportan como
sin él y nunca tocan el sistema real.

Con administrador, el código de verdad escribiría diarios en HKLM\\SOFTWARE\\ZDGE\\State, cambiaría el plan de energía,
la resolución del reloj de Windows o pararía servicios. Aquí:
  · paths.elevated() y native.is_admin() devuelven False (las pruebas que quieren el modo elevado lo simulan con
    mock.patch, como siempre);
  · los diarios «de HKLM» van a un diccionario en memoria, también cuando una prueba simula el modo elevado.
GPL-3.0-only."""
import native
import paths

STATE: dict[str, str] = {}

paths.elevated = lambda: False
native.is_admin = lambda: False
paths._state_get = lambda p: STATE.get(paths._state_name(p))


def _set(p, data, flush=False):
    STATE[paths._state_name(p)] = data


paths._state_set = _set
paths._state_del = lambda p: STATE.pop(paths._state_name(p), None)
