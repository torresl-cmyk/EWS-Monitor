# EWS Global

Monitor personal con alertas de Telegram. GitHub Actions solicita una consulta a los minutos 00, 15, 30 y 45 de cada hora. Puede haber demoras. Una ejecución ordinaria que llega menos de diez minutos después de la última consulta se omite. Los trabajos se serializan y el historial conserva los eventos anteriores a la migración.

## Cobertura y criterios iniciales

| Sector | Lecturas | Umbral de aviso |
|---|---|---|
| Internet | IODA en DE, FR, GB, ES, IT, NL, CH, SE y PL | Caída de al menos 20 % en la mediana de las últimas tres muestras consecutivas de redes que responden respecto de la mediana de hasta siete días, excluidas las últimas dos horas. Se exige al menos un día de referencia. |
| Electricidad | Francia (RTE), Alemania (Bundesnetzagentur, SMARD, CC BY 4.0), California (CAISO) y Nueva York (NYISO) | Dos observaciones consecutivas de demanda al menos 20 % por debajo del pronóstico del operador. Son cuatro zonas de referencia. La diferencia por sí sola no confirma un apagón. |
| Aviación comercial | FlightAware, aeropuertos JFK, ATL, ORD, LHR, CDG y FRA, y total mundial | 50 cancelaciones acumuladas en el día en un aeropuerto o 5.000 globales. No se suman los aeropuertos al total mundial. No se cuentan las demoras. |
| Jets | RSS de ews.kylemcdonald.net | Evento EWS de nivel 5 publicado en la última hora. Se conserva el identificador del último evento notificado. La fuente solo publica eventos de nivel 5. |
| Nube | AWS, Azure, Google Cloud y Cloudflare | Aviso vigente de AWS iniciado en las últimas 24 h (los anteriores quedan en nivel 2), publicación reciente de Azure en 24 h salvo cierre identificado, interrupción o gravedad alta en Google Cloud, incidente mayor o crítico en Cloudflare. Comprobar el alcance en la página oficial. |

Una consulta completa comprende 25 indicadores de cuatro sectores. Las observaciones tienen diferentes demoras y los indicadores pueden compartir una causa. Los enlaces de contraste y prensa son para verificación manual. Los umbrales son experimentales. Una alerta indica anomalías en las mediciones, sin determinar causas, riesgo personal o probabilidad de una crisis.

## Telegram y auditoría

- Nivel 0 indica una lectura ausente. Niveles 1 y 2 quedan en el historial. Un sector con aviso activa nivel 3, dos sectores nivel 4 y tres o más nivel 5. El nivel global es independiente del nivel del RSS.
- Alerta al aparecer una señal importante, al escalar y cada hora si continúa en 4 o 5. El cierre requiere que las señales activas se despejen. Los datos ausentes no cierran por sí mismos un episodio.
- Aviso técnico si una lectura falla en tres consultas consecutivas, más aviso de recuperación. Si todo el proceso de GitHub se detiene no puede alertar por su propia ausencia.
- Latido en la primera consulta del sábado a partir de las 15 h de Buenos Aires. La entrada manual heartbeat solicita un latido. Un envío rechazado por Telegram se vuelve a evaluar en la próxima consulta. La entrega y el guardado en Git no son una transacción atómica.
- El archivo ews_log.csv es público. La fila global resume los avisos enviados. En ews_state.json se guardan episodios y marcas temporales. Los secretos TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID solo se configuran en GitHub Actions.
- El trabajo de verificación disparado por cambios de código usa datos públicos y carece de secretos. Revisar la línea «Lecturas válidas» y las advertencias incluso si el trabajo termina correctamente.

## Pruebas

Python 3.12 y base de husos horarios del sistema. No requiere paquetes Python adicionales.

```sh
python -m unittest -v test_ews_signals test_global
python ews_global.py --dry-run
```

En modo de prueba no se envían mensajes ni se escriben los archivos del monitor. El flujo en producción usa ews_global.py. Los módulos anteriores aportan funciones reutilizadas y no deben programarse por separado.
