# 006 · Evolución de los eventos: dispositivo y reinicio

- **Estado:** aceptada
- **Fecha:** 2026-11-28

## Contexto

El MVP 6 del Taller de Ensamblado suma una versión para Meta Quest. Con ella, el evento `assembly_started` cambió:

- **Antes:** enviaba `mobile`, un booleano. El visor corre Android, así que con ese campo se habría registrado como móvil.
- **Ahora:** envía `device`, con tres valores: `desktop`, `mobile` o `xr`. También mantiene `mobile`, que vale `true` solo en un celular.

Además, el Taller va a sumar la opción de **reiniciar el armado**: desarmar lo construido y devolver las piezas a su posición inicial, sin cerrar la sesión. Ya existe el evento `assembly_reset`, aunque todavía ningún control lo dispara.

En Atlas ya hay sesiones con el formato anterior, y conviven con las nuevas en la misma colección. Las dos clases de documentos tienen que poder procesarse igual.

## Decisión

1. **Una sola simulación para web y visor.** El visor no es otra simulación sino otra forma de interactuar con los mismos muebles y los mismos objetivos, como ya pasaba con móvil y escritorio. `device` es una dimensión más para filtrar y agrupar.
2. **Los eventos crudos nunca se reescriben.** Se guardan como los envió la simulación, en cualquier versión. Lo que se normaliza son los campos derivados (`context` y `summary`), y el analizador sabe leer las dos versiones de los eventos.
3. **`context.device` existe en todas las sesiones.** En las sesiones anteriores se deduce de `mobile`: `true` es `mobile` y `false` es `desktop`. Esas sesiones no pueden ser de un visor, porque el visor llegó con `device`. Una migración recalcula el `context` de las sesiones ya guardadas desde sus eventos, sin modificarlos.
4. **`mobile` se mantiene como filtro de compatibilidad.** `mobile=true` equivale a `device=mobile`, y `mobile=false` equivale a `device=desktop`. Así, el tablero publicado sigue funcionando sin cambios: en "Escritorio" no se mezclan las sesiones del visor, y en "Todos" se incluyen.
5. **Un reinicio no cierra la sesión: abre un nuevo intento.** El resumen suma el esfuerzo de todos los intentos y toma el resultado del último. Cada intento queda detallado en el resumen. El cálculo pasa a `summary_version: 2`.

## Alternativas consideradas

- **Una simulación aparte para el visor** (`taller-ensamblado-xr`). No requería cambios, pero para comparar plataformas había que cruzar dos simulaciones. Además, no resolvía que el visor se reporte como móvil.
- **Reescribir los eventos viejos** para agregarles `device`. Unificaría los documentos, pero alteraría el registro original de lo que envió la simulación.
- **Resolver la compatibilidad en cada consulta**, con un `$or` entre `device` y `mobile`. No toca los documentos, pero obliga a repetir esa regla en cada filtro, agrupación e índice.
- **Cerrar la sesión en cada reinicio y abrir otra.** Simplifica el resumen, pero parte en varias sesiones lo que la persona vivió como un solo recorrido, con un solo alias.

## Consecuencias

- El tablero puede comparar escritorio, móvil y visor dentro de la misma simulación. Algunas métricas no son comparables entre dispositivos: el visor no tiene rotaciones, y sus tolerancias de encastre son distintas (ver [métricas](../metricas.md#criterios-del-taller)).
- La API se publica antes que el tablero: el tablero actual sigue funcionando, y la categoría Visor XR aparece cuando se actualice.
- Las sesiones con `summary_version: 1` no se recalculan. Ninguna tiene reinicios, así que su resumen es igual con los dos cálculos.
- Las primeras pruebas del visor, compiladas antes de que existiera `device`, quedaron registradas como móvil. No se pueden distinguir por sus eventos y, si hace falta, se corrigen a mano.
