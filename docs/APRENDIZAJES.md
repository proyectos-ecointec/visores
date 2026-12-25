# Aprendizajes sobre visores web de mapas

Lo que vamos aprendiendo al hacer estos visores: qué funciona, qué se descarta y por qué. Documento técnico y público.
El programa que los genera desde QGIS está en `eae-urbanismo`; aquí se publica el resultado.

## Cómo son estos visores
- Una página estática: `index.html` y, si pesa, `datos/` y `fotos/`. Sin servidor, sin librerías externas y sin claves.
- Se abren con doble clic, sin conexión (solo el mapa base y los servicios en línea la necesitan).
- Salen solos del proyecto de QGIS: árbol de capas, temas, símbolos, etiquetas y leyenda. No se editan a mano.
- El mapa se dibuja en un `canvas` propio. Las capas grandes se parten en un nivel general y teselas de detalle.

## Cuándo basta con esto y cuándo no
| Situación | Solución |
|---|---|
| Consultar, comparar, medir, descargar, imprimir | Visor estático |
| Datos que cambian cada pocos meses | Visor estático, regenerado |
| Editar en línea, usuarios con permisos, datos que cambian a diario | Base de datos y servidor de mapas (PostGIS con QGIS Server o GeoServer) |

El servidor cuesta mantenimiento, seguridad y copias: solo compensa en el último caso.

## Qué funciona
- **Abrir sin servidor (`file://`)**: `fetch` de ficheros locales no funciona; los datos se cargan con `<script>`. Las teselas
  de otro servidor impiden leer los píxeles del `canvas`.
- **Muchos puntos**: agruparlos en una cuadrícula **fija al terreno**, no a la pantalla, para que los grupos no bailen al mover
  el mapa. El número va dentro y un anillo enseña el reparto por clases.
- **Mapa de calor**: hay que decir que la escala es relativa a lo que se ve. No es una medida, es una orientación.
- **Puntos escondidos**: si un punto no se ve suelto (está agrupado o en el mapa de calor), pulsar encima no debe abrir su ficha.
- **Gráficos en la ficha**: pocas barras con su cifra. Comparar campos entre sí solo si tienen la misma unidad; con uno solo,
  compararlo con la media, el mínimo y el máximo de la capa.
- **Cómo llegar y vista de calle**: basta un enlace a Google Maps; no hace falta clave ni se envía nada hasta que se pulsa.

## Leer un shapefile en el navegador
- El `.zip` se descomprime con `DecompressionStream('deflate-raw')`, incluido en los navegadores actuales. `.shp` y `.dbf` son
  binarios sencillos: no hace falta librería. El archivo no sale del equipo de quien lo abre.
- **Sistema de coordenadas**: leer siempre el `.prj`. En España aparece ED50; dibujarlo como ETRS89 lo desplaza unos 200 m sin
  que se note, así que es mejor rechazarlo y explicar cómo convertirlo.
- **Acentos**: mirar el `.cpg`; si falta, probar UTF-8 y, si no es válido, Windows-1252.
- **Huecos**: en un shapefile el contorno exterior va en sentido horario y los huecos al contrario; hay que asignar cada hueco a
  su polígono, y puede haber islas dentro de los huecos.

## Fiabilidad
- Ningún fallo en silencio: si no han llegado todos los datos, la tabla y el análisis tienen que decirlo.
- Cada visor lleva la fecha y una huella de su interfaz, para no publicar por error una versión antigua sobre otra más nueva.
- Las pruebas se hacen en un navegador real, abriendo el visor como lo abriría cualquiera, y dicen también qué no han comprobado.
- Archivos dañados o ajustes mal escritos: avisar con una frase que diga qué hacer.

## Publicar en abierto
- Comprobar antes qué capas salen: nada de especies amenazadas, parcelas con titulares ni material de trabajo.
- Las fotos pueden llevar dentro la ubicación, la fecha y el aparato: quitar los metadatos. Copiar solo las que el visor usa.
- GitHub Pages admite 1 GB por sitio: con muchas fotos hace falta otro alojamiento.
- Citar siempre la fuente y la licencia de cada capa y del mapa base.

## Qué se descarta
- **Teselas directas de Google o Bing**: direcciones internas, no un servicio autorizado para esto. Se usan IGN, PNOA y OSM.
- **Librerías cargadas de internet**: el visor dejaría de funcionar sin conexión y dependería de terceros.
- **Todo el GeoJSON de golpe, sin simplificar**: lento o imposible en un móvil.
- **Rutas calculadas por un servicio externo**: envían la ubicación del usuario a un tercero.

## Por mejorar
- Uso completo con teclado y lector de pantalla (leyenda, listas, tabla y cortinilla dependen del ratón).
- Botón «atrás» del navegador para volver a la vista anterior.
- Seguimiento continuo de la ubicación para el trabajo de campo.
