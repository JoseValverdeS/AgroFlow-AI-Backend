# AgroFlow Edge — Cheat sheet del técnico de campo

> **Una página. Pegar plastificada dentro de la caja IP67 del Pi.**
> Fuente de verdad completa: [`firmware-pi5-design.md`](./firmware-pi5-design.md).

## Instalación de una Pi nueva (runbook)

1. Flashear SD con **Raspberry Pi OS Bookworm 64-bit Lite** desde Imager.
   En *Edit Settings* (Ctrl+Shift+X): hostname `agroflow-edge-XXXX`,
   user `agroflow`, SSH por llave, WiFi de la finca, TZ
   `America/Costa_Rica`.
2. SSH al Pi como `agroflow` y correr:
   ```
   curl -fsSL https://<repo>/raw/main/install.sh | sudo bash
   ```
   (o clonar y correr `install.sh` localmente).
3. **Reclamar el device** desde la app (`POST /v1/devices/claim`). La
   app entrega `mqtt_username`, `mqtt_password` y los UUIDs de
   `device_id`, `org_id`, `zone_id`, `field_id` y de cada sensor.
4. Editar `/opt/agroflow-edge/.env` con esos valores. Plantilla
   completa: ver §7.4 del diseño.
5. Arrancar:
   ```
   sudo systemctl enable --now agroflow-edge
   sudo systemctl status agroflow-edge        # debe estar "active (running)"
   ```
6. Verificar en la app que el device aparece **online** y que
   `last_seen_at` se actualiza cada minuto.

## Comandos operativos comunes

| Acción | Comando |
|---|---|
| Ver estado del servicio | `sudo systemctl status agroflow-edge` |
| Logs en vivo | `sudo journalctl -u agroflow-edge -f` |
| Últimas 50 líneas | `sudo journalctl -u agroflow-edge -n 50 --no-pager` |
| Solo errores | `sudo journalctl -u agroflow-edge -p err -n 50` |
| Reiniciar (tras editar `.env`) | `sudo systemctl restart agroflow-edge` |
| Parar el servicio | `sudo systemctl stop agroflow-edge` |
| Deshabilitar al boot | `sudo systemctl disable agroflow-edge` |
| Ver `.env` | `sudo cat /opt/agroflow-edge/.env` |
| Editar `.env` | `sudo -u agroflow nano /opt/agroflow-edge/.env` |
| Verificar I²C / BME280 | `sudo i2cdetect -y 1` (debe mostrar 0x76 o 0x77) |
| Verificar UART / DX-LR02 | `ls -l /dev/ttyAMA0 /dev/serial0` |
| Verificar temperatura CPU | `vcgencmd measure_temp` |
| Verificar throttling | `vcgencmd get_throttled` (debe ser `0x0`) |
| Verificar conectividad broker | `ping -c 3 mqtt.agroflow.dev` |
| Test de publicación MQTT | `mosquitto_pub -h mqtt.agroflow.dev -p 8883 --capath /etc/ssl/certs -u $(grep AGROFLOW_MQTT_USERNAME /opt/agroflow-edge/.env \| cut -d= -f2) -P '<pass>' -t test -m hi` |

## Rotar password MQTT

1. Backend: `POST /v1/devices/{id}/rotate-credentials` → nueva password (una vez).
2. Pegar en `AGROFLOW_MQTT_PASSWORD` del `.env`.
3. `sudo systemctl restart agroflow-edge`.
4. Confirmar `mqtt_connected` en `journalctl -u agroflow-edge -n 20`.

## Si el firmware no arranca

1. `sudo systemctl status agroflow-edge` → leer la causa.
2. Casos comunes:
   - `start-limit-hit` → crash loop. Ver `journalctl -u agroflow-edge -n 100` para el traceback.
   - `auth failed` (CONNACK 5) → password incorrecta o backend rotó credenciales.
   - `connection refused` → broker caído, o `AGROFLOW_MQTT_HOST` incorrecto.
   - `permission denied` en I²C/UART → user `agroflow` falta los grupos
     `i2c, gpio, dialout, video` (`sudo usermod -aG i2c,gpio,dialout,video agroflow` y reboot).
3. Si el `.env` quedó corrupto, copiar de `.env.example` y volver a
   reclamar el device en la app.

## Soporte

- Doc completo del firmware: `docs/firmware-pi5-design.md` (repo backend).
- Contrato MQTT: `docs/backend-blueprint.md §9`.
- Esquema de payloads: `docs/data-model-spec.md §7`.
- Contacto ops: <slack #agroflow-edge>.
