# EWS Global

Monitor personal con alertas de Telegram. GitHub Actions solicita una consulta a los minutos 00, 15, 30 y 45 de cada hora. Puede haber demoras. Una ejecución ordinaria que llega menos de diez minutos después de la última consulta se omite. Los trabajos se serializan y el historial conserva los eventos anteriores a la migración.

## Cobertura y criterios iniciales

| Sector | Lecturas | Umbral de aviso |
|---|---|---|
| Internet | IODA en DE, FR, GB, ES, IT, NL, CH, SE y PL | Caída de al menos 20 % en la mediana de las últimas tres muestras consecutivas de redes que responden respecto de la mediana de hasta siete días, excluidas las últimas dos horas. Se exige al menos un día de referencia. |
| Electricidad | Francia (RTE), Alemania (Bundesnetzagentur, SMARD, CC BY 4.0), California (CAISO) y Nueva York (NYISO) | Dos observaciones consecutivas de demanda al menos 20 % por debajo del pronóstico del operador. Son cuatro zonas de referencia. La diferencia por sí sola no confirma un apagón. |
| Aviación comercial | FlightAware, aeropuertos JFK, ATL, ORD, LHR, CDG y FRA | Se evalúa por aeropuerto el mayor porcentaje diario publicado entre salidas y llegadas canceladas. Vigilancia desde 5 %, alerta por encima de 25 %, grave por encima de 40 %, extremo por encima de 50 %. Las tablas de FlightAware publican porcentajes enteros. Se requieren ambas direcciones. Telegram muestra únicamente la tasa máxima entre las lecturas disponibles de los seis aeropuertos y los tres umbrales de alerta. Es el porcentaje de vuelos cancelados de hoy, sin comparar con el control anterior. |
| Jets | RSS de ews.kylemcdonald.net | Evento EWS de nivel 5 publicado en la última hora. Se conserva el identificador del último evento notificado. La fuente solo publica eventos de nivel 5. |
| Nube | AWS, Azure, Google Cloud y Cloudflare | Se evalúan los avisos públicos vigentes en Estados Unidos y Europa, incluidos los de alcance global explícito. |

## Infraestructura digital

- Nivel 1 si no hay incidentes relevantes. Los avisos menores, los ajenos a la zona y los incidentes regionales sin empeoramiento desde hace 24 horas quedan fuera del cálculo.
- Nivel 2 si hay un aviso importante iniciado o agravado en las últimas 24 horas. Se compara cada identificador con la consulta anterior. Una subida de gravedad o ampliación de alcance reactiva la vigilancia. El primer control toma la fecha de inicio del proveedor.
- Nivel 3 para una interrupción crítica multirregional o global mientras siga activa. Nivel 4 para al menos dos proveedores con avisos relevantes en la misma consulta. Nivel 5 si al menos tres proveedores tienen interrupciones críticas. La coincidencia no demuestra una causa común.
- Se usan códigos regionales, ubicaciones, títulos y, en Azure, el comienzo de la descripción cuando falta la ubicación. La clasificación es aproximada. Si un aviso importante carece de ubicación reconocible y no hay otro aviso relevante en el proveedor, se indica cobertura incompleta. Cada proveedor aporta una lectura.
- El archivo de estado conserva identificador, nivel de impacto, áreas reconocidas, alcance y fecha de detección de cambios. Las pruebas manuales leen el estado sin escribirlo.

Una consulta completa comprende 24 indicadores de cuatro sectores. Las observaciones tienen diferentes demoras y los indicadores pueden compartir una causa. Los enlaces de contraste y prensa son para verificación manual. Los umbrales son experimentales. Una alerta indica anomalías en las mediciones, sin determinar causas, riesgo personal o probabilidad de una crisis.

## Telegram y auditoría

- Nivel 0 indica una lectura ausente. El nivel 1 indica normalidad en lo observado. El nivel 2 indica al menos una señal en vigilancia sin alertas. Ambos quedan en el historial. Un sector con aviso activa nivel 3, dos sectores nivel 4 y tres o más nivel 5. El nivel global conserva como mínimo la gravedad más alta de aviación y es independiente del nivel del RSS.
- Alerta al aparecer una señal importante, al escalar y cada hora si continúa en 4 o 5. El cierre requiere que las señales activas se despejen. Los datos ausentes no cierran por sí mismos un episodio.
- Aviso técnico cuando falla más del 20 % o un sector entero en tres consultas consecutivas, más aviso de recuperación. Las fallas aisladas se incluyen en el informe. Si todo el proceso de GitHub se detiene no puede alertar por su propia ausencia.
- Informe semanal en la primera consulta del sábado a partir de las 15 h de Buenos Aires. La entrada manual heartbeat solicita una única prueba con lecturas actuales sin modificar estado ni historial. Un envío rechazado por Telegram se vuelve a evaluar en la próxima consulta. La entrega y el guardado en Git no son una transacción atómica.
- El archivo ews_log.csv es público. La fila global resume los avisos enviados. En ews_state.json se guardan episodios y marcas temporales. Los secretos TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID solo se configuran en GitHub Actions.
- El trabajo de verificación disparado por cambios de código usa datos públicos y carece de secretos. Revisar la línea «Lecturas válidas» y las advertencias incluso si el trabajo termina correctamente.

## Informe ordenado por prioridad

Se muestran cinco rubros. Jets y vuelos comerciales cuentan como un solo sector para la gravedad. Se ordenan por el mayor nivel observado y los aeropuertos por su mayor tasa de cancelación. Los avisos semanales cuentan mensajes de alerta enviados, incluidas actualizaciones. La escala describe señales observadas, sin estimar la probabilidad de crisis.

Las flechas comparan el valor con el control anterior dentro de 90 minutos. Aviación se excluye de las comparaciones del informe. Los cambios porcentuales se expresan en puntos porcentuales. Desde siete días con datos se muestra para indicadores en vigilancia o alerta la mediana de la última medición de la misma hora argentina por día en los 30 días anteriores. La comparación es informativa y no modifica umbrales.

## Pruebas

Python 3.12 y base de husos horarios del sistema. No requiere paquetes Python adicionales.

```sh
python -m unittest -v test_ews_signals test_global
python ews_global.py --dry-run
```

En modo de prueba no se envían mensajes ni se escriben los archivos del monitor. El flujo en producción usa ews_global.py. Los módulos anteriores aportan funciones reutilizadas y no deben programarse por separado.
