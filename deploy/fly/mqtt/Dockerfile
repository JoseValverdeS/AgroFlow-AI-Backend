# =============================================================================
# Mosquitto 2 para Fly.io — broker MQTT de AgroFlow
#
# Build:
#   El `pwfile` (credenciales del usuario `backend`) se genera localmente con:
#     docker run --rm eclipse-mosquitto:2 mosquitto_passwd -b -c /tmp/pw backend "<pass>"
#   y se coloca en `deploy/fly/mqtt/pwfile` antes de `fly deploy`.
#
#   `pwfile` está en .gitignore — nunca se commitea.
# =============================================================================

FROM eclipse-mosquitto:2

# Config y credenciales hasheadas.
COPY mosquitto.conf /mosquitto/config/mosquitto.conf
COPY pwfile         /mosquitto/config/pwfile

# Mosquitto exige permisos restrictivos en el password file.
USER root
RUN chmod 0700 /mosquitto/config/pwfile \
 && chown mosquitto:mosquitto /mosquitto/config/pwfile \
 && chmod 0644 /mosquitto/config/mosquitto.conf

USER mosquitto

EXPOSE 1883

CMD ["/usr/sbin/mosquitto", "-c", "/mosquitto/config/mosquitto.conf"]
