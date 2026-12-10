# Datos de equipo: filtros y cámaras (schema_version 1.0)

Dos archivos JSON estáticos que viajan con Astro Library. La app **no** consulta internet. Sirven para:

1. Resolver lo que dicen los headers `FILTER` e `INSTRUME` y obtener una entrada con datos de equipo.
2. Mostrar al usuario dos tablas (Filtros y Cámaras) para que vea que filtro y cámara son parámetros más del panel de rechazo.
3. Escalar los umbrales del panel según el equipo (pixel, filtro, tipo de sensor), no según las imágenes.

Generados el 2026-12-07. Cada entrada cita sus fuentes en `sources`. Los datos que no se pudieron verificar quedan en `null` y aparecen en `pending`.

## Prioridad de datos

**Header > cameras.json > valores por defecto.** Si el FITS trae `XPIXSZ`, `BAYERPAT`, `EGAIN`, `XBINNING` o `FOCALLEN`, se usan esos valores. La tabla solo rellena lo que falte. Ojo: StellaVita escribe `XPIXSZ` ya multiplicado por el binning.

## Cómo hacer la coincidencia

- Normalizar: pasar a mayúsculas y quitar espacios, `-` y `_` (en INSTRUME, quitar también sufijos como `(ASCOM)` o `Camera`).
- Normalizar: mayúsculas, sin acentos, α/β → ALPHA/BETA, sin espacios / guiones / guiones bajos / puntos.
- Los alias de los genéricos de canal (`lum`, `rgb_r/g/b`, `nb_ha`, `nb_oiii`, `nb_sii`, `nb_hb`, `nb_nii`) deciden además el
  **nombre canónico** de la toma (L, R, G, B, Ha, OIII, SII, Hb, NII) con el que la app agrupa y crea `organized/<FILTRO>/`
  (`filter_names.py`). Ampliados 2026-12-07 (Hydrogen-alpha, Oxygen III, Sulphur II, Azufre, Hidrógeno alfa…).
- Probar primero la coincidencia exacta con los `aliases` normalizados. Si no hay ninguna, usar el alias más largo contenido en el texto.
- **Filtros:** si no coincide ningún producto, usar la entrada genérica (`generic: true`). Si `FILTER` falta, usar `none`.
- **Reglas de contexto:** con `INSTRUME` = Seestar y `FILTER` = `LP` o `IRCUT`, usar `seestar_lp` o `seestar_ircut` en lugar de las genéricas `lp_generic` o `uvir`.
- **Atik:** las versiones mono y color comparten alias (por ejemplo `Atik 460EX`). Hay que desempatar con `BAYERPAT`: si existe, es color.
- Los alias son patrones derivados del nombre comercial. Solo `ATR2600C` está confirmado en headers reales (campo `aliases_seen_in_headers`). Conviene añadir a ese campo cada alias nuevo que aparezca en los FITS del usuario.

## filters.json

Nivel superior: `schema_version`, `generated`, `matching`, `emission_lines_nm` (Ha 656.3, Hb 486.1, [OIII] 495.9/500.7, [NII] 654.8/658.3, [SII] 671.6/673.1, en aire), `types`, `verification_levels` y `filters[]`.

| Campo | Significado |
|---|---|
| `id` | Clave estable (snake_case) |
| `name`, `manufacturer` | Nombre y fabricante. `manufacturer` es null en las genéricas |
| `name_en` | Opcional (genéricos): nombre en inglés; la app lo muestra con la interfaz en inglés (`eq.filter_display_name`) |
| `generic` | `true` = clase genérica (L, R, Ha, ...), no un producto |
| `aliases` | Textos posibles en `FILTER` |
| `type` | `sin_filtro`, `banda_ancha`, `antipolucion_banda_ancha`, `multibanda` o `banda_estrecha` |
| `channel` | Canal (L, R, G, B, Ha, OIII, SII, Hb, NII) o null |
| `bands[]` | `{line, cwl_nm, fwhm_nm, range_nm:[lo,hi], peak_transmission_pct}`. En banda estrecha, `cwl_nm` es la línea objetivo |
| `total_bandwidth_nm` | Suma de los FWHM, solo si todos son conocidos. Sirve para escalar el fondo esperado |
| `recommended_camera` | mono, OSC o ambas |
| `fast_optics_min_fratio` | f/ más rápido que admite el fabricante (null = no publicado) |
| `effects` | `{background, seeing, exposure, stars, rejection_hint}`, notas cualitativas para la UI y los umbrales |
| `notes`, `verification`, `pending`, `sources` | Notas, nivel de verificación, campos sin verificar y URLs |

## cameras.json

Nivel superior: `schema_version`, `generated`, `matching`, `units`, `verification_levels`, `sensors` (sensor → `pixel_um` y cámaras que lo usan, como respaldo cuando solo se conoce el sensor) y `cameras[]`.

| Campo | Significado |
|---|---|
| `id`, `manufacturer`, `model` | Identificación |
| `aliases`, `aliases_seen_in_headers` | Patrones para `INSTRUME` y alias confirmados en FITS reales |
| `sensor`, `sensor_size_mm` | Modelo de sensor y tamaño [ancho, alto] |
| `color` | `osc` o `mono` |
| `bayer_pattern` | RGGB, etc. (solo OSC; null si no está publicado) |
| `pixel_um`, `resolution` | µm y [ancho, alto] |
| `read_noise_e` | `{min, max}` en e-, según la ganancia. Si `max` es null, es el valor único publicado |
| `full_well_e`, `adc_bits`, `peak_qe_pct` | Pozo (modo de máximo pozo publicado), bits del ADC y QE pico |
| `reference_gain` | Modo o ganancia de referencia (HCG, e-/ADU, ruido y pozo en ese punto) si está publicado |
| `cooled`, `integrated_focal_mm` | Refrigerada; focal integrada (solo telescopios inteligentes) |
| `notes`, `verification`, `pending`, `sources` | Igual que en filtros |

## Contenido

- **Filtros: 53 entradas.** 13 clases genéricas (sin filtro, clear, L, R, G, B, Ha, OIII, SII, Hb, NII, UV/IR, antipolución) y 40 productos de Antlia, Optolong, ZWO, Baader, Astronomik, IDAS, SVBONY, Seestar y DWARF 3. Por verificación: 9 verificados, 27 parciales y 4 por verificar.
- **Cámaras: 67 entradas** de ToupTek, ZWO, QHY, Player One, SVBONY, Atik, SBIG, Seestar y DWARF, más 27 sensores. Por verificación: 1 verificada, 64 parciales y 2 por verificar.

## Por verificar (lo más importante)

**Equipo de prueba**
- **ANTQUAD (Antlia Quad Band):** el fabricante no publica el FWHM de ninguna banda, solo dice "broad bandpass" (pasa Hb, OIII, Ha, NII y SII, admite hasta f/2 y deja pasar NIR). Falta saber si la ATR2600C tiene ventana AR o UV/IR, porque cambia cuánto NIR entra.
- **ATR2600C:** QE pico exacto (la ficha solo dice >80%). El alias de catálogo `ATR3CMOS26000KPA` no está confirmado. El resto está verificado con el PDF del fabricante: ruido 0.70-2.77 e-, pozo 51 ke-, 16 bits, y en HCG a ganancia 100 0.25 e-/ADU, 0.94 e- y 16.5 ke-.

**Filtros**
- FWHM sin publicar: L-Quad Enhance, IDAS NBZ original, DWARF 3 dual-band y la Seestar con IRCUT (falta su rango).
- Anchos tomados del nombre comercial, no de una tabla de especificaciones: ALP-T 3 nm y 3.5 nm, Astronomik 12 nm / OIII 6 nm / SII 6 nm, NBZ-II y NBZex.
- Hay que confirmar si los anchos de ZWO Duo-Band (OIII 35 / Ha 15 nm) y L-eNhance (24 / 10 nm) son FWHM.
- Rangos en nm de ZWO LRGB y Optolong CLS: solo se publican como gráficas.
- Transmisión pico de la mayoría de los productos (14 entradas).
- Qué escriben realmente Seestar y DWARF en el header `FILTER`.

**Cámaras**
- QE pico y ganancia de referencia (unity/HCG): faltan en la mayoría de ZWO, QHY y Atik (46 entradas cada uno).
- Patrón Bayer: solo está publicado para ATR2600C (de los headers del usuario) y Player One (RGGB). En 36 entradas OSC queda null y la app debe leer `BAYERPAT`.
- Los datos de muchas ZWO vienen de guías de tiendas o reseñas (astropix y Agena), no de la ficha del fabricante. Además hay discrepancias: para la ASI2600 se usó el pozo de 73 ke- de la ficha actual de ZWO, aunque fuentes antiguas dicen 50 ke-.
- Seestar S30 y DWARF 3: ruido, pozo, bits y QE. Hay que mirar los datos de la ASI662MC y la ASI678MC, que usan el mismo sensor.
- `INSTRUME` real de Seestar y DWARF.

## Productos no incluidos todavía

Askar ColorMagic, STC Astro-Duo/Multispectra, Chroma, Antlia LRGB/V-Pro, IDAS LPS-D1/D2/D3, Moravian, Altair, Canon/Nikon DSLR y QHY268M/C en modo de pozo extendido. Se pueden añadir con el mismo esquema.

## user_filters.json (filtros del usuario)

Se crea al pulsar **Nuevo…** en el diálogo de confirmación de filtros. Mismo esquema que `filters.json`
(`id` `user_<nombre>`, `aliases`, `type`, `channel`, `bands[{line, cwl_nm, fwhm_nm}]`, `total_bandwidth_nm`, `notes`,
`verification: "usuario"`). Sus alias se buscan antes que los de `filters.json`. `filters.json` nunca se modifica.

## telescopes.json

Catálogo para nombrar telescopios y objetivos como «Marca – Modelo» al importar. Cada entrada: `brand`, `model`, `smart` (telescopio inteligente) y `focal_mm` (`null` si no hay dato verificado: la confirma el usuario). Traen focal el ZWO Seestar S50 (de `cameras.json`) y los lentes de cámara de focal fija (la que indica su nombre); los zoom van sin ella.
