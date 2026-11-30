# Bot de tendencia/momentum para BingX + Telegram + Railway (papel por defecto)

Un solo bot con dos estrategias intercambiables (`STRATEGY=momentum|donchian`), el mismo trader para papel y real,
y herramientas de validación honestas. **Arranca en papel (`DRY_RUN=true`) y no envía ninguna orden a BingX.**

## Estado real de la evidencia (con tus propios datos)
| Qué | Resultado en TEST (fuera de muestra) |
|---|---|
| Búsqueda en 240 combinaciones (screener) | R neto medio −0.038 · solo 18 % positivas · mejor t = 1.58 (por azar se espera ~2.76) |
| Donchian 20 + EMA100, trailing 3 ATR, 4h | R −0.062, t −1.03 (las 18 variantes Donchian 4h son negativas) |
| Momentum 48 velas > 3 ATR, trailing 3 ATR, 4h | R +0.02, t 0.56, ≈ 0 con costes ×2 |

**Ninguna estrategia tiene ventaja demostrada.** Por eso el valor por defecto es papel: el bot recoge datos nuevos y
`analiza_csv.py` decide con criterios fijos. No pases a real sin un PASA.

### Momentum 48×3 por temporalidad (730 días, 72 monedas, TEST = último 40 %, 2026-11-30)
| TF | R neto test | t (error semanal) | costes ×2 | sin abiertas al final | coste en R | veredicto |
|---|---|---|---|---|---|---|
| 30m | −0.073 | −3.09 | −0.144 | −0.072 | 0.071 | 1/8 |
| 1h | −0.026 | −0.72 | −0.077 | −0.026 | 0.051 | 2/8 |
| 2h | −0.051 | −1.04 | −0.087 | −0.051 | 0.036 | 2/8 |
| 4h | +0.026 | +0.48 | +0.001 | +0.025 | 0.025 | 4/8 |
| 6h | +0.007 | +0.12 | −0.012 | +0.005 | 0.020 | 4/8 |
| **8h** | +0.076 | +1.09 | +0.059 | +0.072 | 0.017 | 6/8 |
| **12h** | +0.089 | +1.36 | +0.076 | +0.072 | 0.014 | 6/8 |
| 1d | +0.078 | +0.87 | +0.069 | **−0.022** | 0.009 | 6/8 (5/9 con el control nuevo) |

Lectura honesta: (1) cuanto más corta la TF, peor: el coste fijo en R se come una señal que ya era pequeña; ≤ 2h es negativo
con t hasta −3. (2) 8h/12h son lo menos malo, pero ningún t llega a 2 y el IC95 % incluye 0; con 8 TF probadas sobre los mismos
datos el mejor t esperable **solo por azar** es ≈ +1.4, y el mejor real es +1.36. (3) El 1d positivo era un espejismo: 60 operaciones
abiertas al final (a mercado, una misma racha) suman +52 R de los +42 R totales. (4) El signo por lados cambia entre train y test
(SHORT bueno en train, LONG bueno en test): es régimen, no ventaja. **Por eso el bot pasa a 12h solo para medir en papel con datos
nuevos; nada de esto justifica real.**

## Estrategias
- **momentum** (defecto): al cierre de una vela, si el precio se movió más de `MOM_THR` ATR en `MOM_LOOKBACK` velas
  (primer cierre que lo cumple), LONG si subió, SHORT si bajó.
- **donchian**: LONG si cierra sobre el máximo de `BREAK_LEN` velas y sobre la EMA`EMA_LEN`; SHORT al revés.
- Salida común: stop inicial `K_STOP` ATR; trailing a `K_TRAIL` ATR del extremo (solo a favor); sin objetivo fijo.
  Una operación por moneda. Costes: comisión + deslizamiento en R.

## Seguridad y cambios respecto a versiones anteriores
- **Papel sin tope** (`PAPER_MAX_OPEN=0`): registra todas las señales para juntar datos rápido; `MAX_OPEN` se simula después.
- **Freno semanal en real** (`WEEKLY_LOSS_R=6`): si las reales de 7 días suman ≤ −6 R no se abren más.
- **No reabre en la misma vela** en que cierra (igual que el backtest).
- **Señales viejas ignoradas** (`SIGNAL_MAX_AGE_SECS=900`): al arrancar no entra con el precio de una vela cerrada hace horas.
- Estado guardado de forma atómica; sin spam de Telegram por señales omitidas.

## Avisos de cierre (v3)
La regla solo sale por stop (trailing). Lo que avisa el bot:
- 🔁 cada vez que el trailing sube/baja el stop (`mueve tu stop a ...`);
- 🚨 **papel**: en cuanto el último precio toca el stop vigente (`WATCH_STOP`, comprobado cada `MONITOR_SECS`), sin esperar al cierre
  de la vela (en 1d eso eran hasta 24 h). La contabilidad sigue haciéndose al cierre de vela con la misma regla que el backtest;
- ⚠️ **señal contraria** sobre una moneda con operación abierta: se avisa y se anota; la regla NO cierra por eso (no hay evidencia);
- ✅/❌ al cerrar: resultado en R, pico y peor punto de la operación. En real el cierre se detecta cada `MONITOR_SECS` y, si no fue
  el stop (cierre manual), ya no se usa el nivel del stop como precio de salida.

## Aprendizaje (learn.py)
El bot **no se reajusta solo**: con unos cientos de operaciones casi toda "lección" es azar (tu screener: mejor t 1.58 frente a ~2.76
esperable por casualidad). En su lugar: **registra** cada operación con su contexto, **mide** 7 hipótesis fijas con error agrupado por
semana y corrección de Holm, y solo marca un HALLAZGO si pasa Holm, mantiene el signo en las dos mitades y tiene ≥ 30 por grupo.
Informe por Telegram cada `LEARN_EVERY_HOURS` o a mano: `python learn.py --state state.json`.
Un hallazgo es una candidata: adóptala con `MIN_STRENGTH` / `COOLDOWN_LOSSES` / `MAX_SAME_DIR` / `SIDE_FILTER` / `MAX_COST_R`
(solo actúan en REAL; el papel registra todo para seguir midiéndolos) y confírmala con operaciones nuevas.
Lo único que se corrige sin mucho riesgo son los **costes reales**: en real se guarda el precio de entrada ejecutado y learn.py avisa si el
deslizamiento medio supera lo supuesto en `SLIP_PCT`.

## Archivos
| Archivo | Función |
|---|---|
| main.py | Escáner por cierre de vela, señales, estado periódico |
| strategy.py | Señales (momentum, donchian) y regla de gestión única (`advance`) para backtest, papel y real |
| trader.py | Papel o real: apertura, trailing, cierre, estadísticas, freno semanal |
| backtest.py | Backtest con datos reales de BingX (`--strategy momentum|donchian`) |
| analiza_csv.py | TRAIN/TEST, error agrupado por semana, costes ×2/×3, sin mejores monedas, cuenta con MAX_OPEN, veredicto |
| learn.py | Lecciones de las operaciones cerradas: salidas, hipótesis fijas con Holm, señal contraria, costes reales |
| screener.py · selftest.py | Búsqueda masiva con calibración del azar y prueba del propio método |
| bingx.py · telegram_bot.py · indicators.py · config.py | Soporte |

## Paso 1 · Validar
```
pip install -r requirements.txt
python backtest.py --strategy momentum --tfs 8h,12h --symbols 100 --days 730 --max-bars 3000 --out trades.csv
python backtest.py --strategy donchian --tfs 4h --symbols 100 --days 730 --out trades_d.csv
python analiza_csv.py --file trades.csv --split-frac 0.6 --pruebas-previas 6
```
`--pruebas-previas` = cuántas TF/configuraciones ya probaste antes sobre estos mismos datos (para comparar el mejor t con lo que da el azar).
Las operaciones sin resolver al terminar los datos se valoran a mercado; el veredicto incluye un control "sin esas abiertas".
Criterio (fijado antes de mirar): en TEST R neto > 0 con t ≥ 2, IC95 % sin 0, positivo con costes ×2 y sin las 5 mejores
monedas, LONG y SHORT positivos, cuenta con `MAX_OPEN` > 0 y n ≥ 300. Solo "PASA" si se cumplen todos.

## Paso 2 · Papel (semanas)
Despliega con `DRY_RUN=true`. Cada cierre llega por Telegram con el acumulado. Después:
```
python analiza_csv.py --state state.json --tf 4h
```
Todo lo del papel cuenta como fuera de muestra. Hacen falta ≥ 300 operaciones.

## Paso 3 · Real (solo si 1 y 2 dan PASA)
`DRY_RUN=false`, empieza en demo (`BINGX_BASE_URL=https://open-api-vst.bingx.com`) y con `RISK_PCT` pequeño.
Entrada a mercado + STOP_MARKET; el trailing mueve el stop en BingX (nuevo antes de cancelar el viejo). Si no se puede
colocar el stop inicial, la posición se cierra al instante.

## Railway
1. Sube todos los archivos a GitHub y despliega desde el repo. 2. Variables: las de `.env.example`
(mínimo `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID`). **Las variables de Railway pisan los valores por defecto:**
borra las de bots anteriores. 3. Crea un Volume en `/data` y pon `STATE_FILE=/data/state.json`. `TIMEFRAMES=12h` (una sola TF por despliegue: hay una operación
por moneda, así que dos TF a la vez se quitan señales entre sí). Si cambias de TF con operaciones abiertas (p. ej. 4h → 12h), el bot
las sigue gestionando hasta cerrar, sin señales nuevas en la TF retirada; sus cierres quedan en `state.json` con su `tf`
(`python analiza_csv.py --state state.json --tf 4h`).
4. Claves de BingX solo en real: permisos de lectura y trading de futuros, sin retiros.

## Límites
- Las pérdidas de tendencia/momentum llegan en rachas; son normales aunque la estrategia fuera buena.
- Con `MAX_OPEN=5` y operaciones de ~19 velas, el real solo tomaría ~12 % de las señales de 12h, elegidas casi al azar (`brk` apenas
  discrimina en momentum): el resultado en real sería muy distinto al del papel sin tope. Pruébalo antes con
  `python analiza_csv.py --file trades.csv --max-open 20 --risk 0.25` (más posiciones, menos riesgo cada una).
- No se modela el funding de los perpetuos (≈ 0.01 %/8 h típico; con operaciones de ~10 días en 12h puede ser del orden del coste actual); el deslizamiento real en monedas pequeñas suele superar el 0.03 %.
- El universo de backtest son monedas activas hoy (sesgo de supervivencia). No es consejo financiero.
