# CasaQuinta

Buscador de **casas y departamentos en venta en la Región de Valparaíso**. Reúne en un solo lugar los avisos de portales (Portal Inmobiliario, Yapo, Chilepropiedades, Top Propiedades, Economicos y otros) y de los sitios propios de más de 150 corredoras e inmobiliarias. Cuando una misma propiedad aparece en varias fuentes, la muestra una sola vez con un botón hacia cada aviso original.

- **Frontend libre, sin login.** Tiene filtros por comuna, tipo, precio en UF o en pesos, dormitorios, baños, m², texto y "solo con ubicación exacta". Ofrece vista de lista y de mapa, ficha con galería de fotos, mapa y botones a todas las fuentes, y una página `/fuentes` con el estado de cada sitio.
- **Scraper multiproceso y multihilo.** Usa un proceso por núcleo y 16 hilos de descarga por proceso, con límite de conexiones y una pausa mínima por sitio.
- **PostgreSQL 18.**
- **Scraping completo diario a las 04:00, hora de Chile.** Usa `America/Santiago`, así que el cambio de horario de verano queda incluido.
- **UF del día con respaldo.** Consulta mindicador.cl, y si falla prueba en orden boostr.cl, findic.cl, la CMF (si hay clave) y la tabla del SII. Como último recurso usa el último valor guardado. Los avisos en pesos se convierten a UF con ese valor, y los avisos en UF a pesos.

## Arranque

```bash
cp .env.example .env        # cambia POSTGRES_PASSWORD
docker compose up -d --build
```

- Frontend: <http://localhost:8080>
- API: <http://localhost:8080/api/docs>

Si la base está vacía, el scraper hace una corrida completa al iniciar (`RUN_ON_START=auto`). Después corre todos los días a las 04:00.

Contenedores:

| Servicio | Qué hace |
|---|---|
| `db` | `postgres:18-alpine`. Volumen montado en `/var/lib/postgresql`, que es la ruta nueva de PG 18 |
| `web` | API + frontend (FastAPI/uvicorn), puerto 8080 |
| `scraper` | Planificador diario. Usa la misma imagen. Monta `./config` para editar las fuentes sin reconstruir |

## Logs

```bash
docker compose logs -f scraper
```

Cuando todo sale bien, cada corrida deja solo dos líneas:

```
INFO  scraper: Iniciando scraping: 178 fuentes, 8 procesos x 16 hilos, UF $41.439,89 (mindicador)
INFO  scraper: Scraping completo: 178/178 fuentes scrapeadas OK · 2.140 páginas de listado · 31.877 avisos vigentes (412 nuevos, 288 dados de baja) · 19.204 propiedades únicas (12.673 avisos duplicados fusionados) · UF $41.439,89 (mindicador) · 52m10s
```

Cuando hay problemas, se agrega una línea por cada fuente afectada:

- `ERROR`: la fuente falló. La línea dice por qué e incluye ejemplos de URL. Si un sitio que antes tenía avisos ahora devuelve 0, también se marca como error y **no** se dan de baja sus avisos.
- `WARNING`: fichas que fallaron, fuente sin avisos válidos, o fuente que se cortó por tiempo.
- Al final viene un resumen `Scraping terminado CON ERRORES` con la lista de fuentes que fallaron.

Con `LOG_LEVEL=DEBUG` también aparece una línea por cada fuente que terminó bien. Los logs rotan (5 × 20 MB).

## Comandos útiles

```bash
docker compose exec scraper python -m app scrape                     # corrida completa ahora
docker compose exec scraper python -m app scrape yapo hound-propiedades   # solo algunas fuentes
docker compose exec scraper python -m app test-source alaluf -n 5    # prueba una fuente SIN escribir en la base
docker compose exec scraper python -m app sources                    # lista de fuentes
docker compose exec scraper python -m app uf                         # UF de hoy (con respaldo)
```

## Cómo funciona

1. **Descubrimiento de fichas** (`app/discover.py`), según el preset de cada fuente:
   - sitemaps (`robots.txt`, `sitemap.xml`, `wp-sitemap.xml`) y API REST de WordPress;
   - plantillas paginadas para los portales, que recorren las 38 comunas por cada tipo;
   - el directorio de corredoras de Top Propiedades;
   - exploración en anchura que sigue los enlaces de listados y de "siguiente";
   - Chromium headless (Playwright) para sitios SPA.
2. **Extracción genérica** (`app/extract.py`). Usa JSON-LD schema.org, OpenGraph, bloques con clases típicas (precio, características, dirección, galería) y regex sobre el texto. Obtiene tipo, operación, precio (UF o CLP, descartando gastos comunes y contribuciones), dormitorios, baños, m², comuna, coordenadas exactas y fotos. Descarta arriendos, vendidas, otros tipos (terrenos, oficinas…) y propiedades fuera de la región.
   - Comuna: reconoce más de 100 localidades, por ejemplo Reñaca → Viña del Mar, Curauma → Valparaíso, Maitencillo → Puchuncaví.
   - Coordenadas: si muchos avisos de una misma fuente repiten las mismas, se asume que son el mapa de la oficina y se descartan.
3. **Incremental.** Una ficha ya conocida no se vuelve a descargar hasta pasados `DETAIL_REFRESH_DAYS`, pero se marca como vista. Un aviso que deja de aparecer en `MISSING_RUNS_TO_DEACTIVATE` corridas exitosas se da de baja. Las URL descartadas se recuerdan por 14 días.
4. **Deduplicación** (`app/dedup.py`). Dos avisos se consideran la misma propiedad si cumplen cualquiera de estas condiciones:
   - comparten el ID global de Top Propiedades o el ID MLC de Mercado Libre;
   - tienen la misma foto principal;
   - coinciden en tipo, comuna, dormitorios y baños, tienen precio a menos de 2 %, y además la superficie difiere menos de 4 % o las coordenadas están a menos de 150 m.

## Fuentes

Están en `config/sources.yaml`, generado desde el mapeo de fuentes, y las puedes editar libremente: el encabezado del archivo explica cada campo. Presets disponibles:

| Preset | Para qué |
|---|---|
| `generic` | Cualquier sitio. Usa sitemap, exploración y la regex genérica de fichas |
| `wordpress` | Agrega la API REST de WordPress |
| `spa` | Usa Chromium |
| `tp_site` | Sitios hechos por Top Propiedades |
| `toppropiedades` | El portal Top Propiedades |
| `portalinmobiliario`, `yapo`, `chilepropiedades`, `economicos` | Los portales del mismo nombre |
| `asp`, `wasi`, `kiteprop`, `convecta` | Plataformas de corredoras |

Para agregar una corredora basta con esto:

```yaml
  - name: Mi Corredora
    base: https://www.micorredora.cl
```

Si queda vacía o con error, revisa `/fuentes` y prueba con `test-source`. Normalmente se arregla dando una URL de inicio (`start`) o una regex de ficha (`detail`).

## Notas y límites

- **Ajuste en la primera corrida.** Los portales grandes (Portal Inmobiliario/Mercado Libre, Yapo, TocToc) cambian su HTML con frecuencia, usan protección anti-bot y sus `robots.txt` pueden prohibir partes del sitio. Por defecto se respeta `robots.txt` (`RESPECT_ROBOTS=true`). La página `/fuentes` y los logs muestran qué fuentes necesitan ajuste.
- **Primera corrida.** Es la más larga porque descarga todas las fichas. Las siguientes solo descargan lo nuevo y lo que toca refrescar.
- **Fotos.** No se descargan: se enlazan a las originales (`referrerpolicy=no-referrer`).
- **Mapas.** Se usan teselas de OpenStreetMap. Con tráfico alto conviene un proveedor propio.
- **Imagen sin Chromium.** `docker compose build --build-arg INSTALL_BROWSER=false` y `ENABLE_BROWSER=false` en `.env`.

## Desarrollo

```bash
pip install -r requirements.txt pytest
pytest tests/test_extract.py
DATABASE_URL=postgresql://... python tests/e2e_local.py   # sitios falsos locales + PostgreSQL real (¡borra las tablas!)
```
