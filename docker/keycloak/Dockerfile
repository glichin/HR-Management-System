# Keycloak with our login theme, pre-built so that it starts quickly
# (https://www.keycloak.org/server/containers). See docs/platform/keycloak.md.
FROM quay.io/keycloak/keycloak:26.8.4@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165 AS build
# Features we do not use are left out, so their endpoints do not exist.
ENV KC_DB=postgres \
    KC_HTTP_RELATIVE_PATH=/auth \
    KC_HEALTH_ENABLED=true \
    KC_FEATURES_DISABLED=account,account-api,admin,ciba,device-flow,impersonation,kerberos,organization,passkeys,recovery-codes,scim-api,token-exchange-standard,web-authn
COPY theme/ /opt/keycloak/themes/
RUN /opt/keycloak/bin/kc.sh build

FROM quay.io/keycloak/keycloak:26.8.4@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165
COPY --from=build /opt/keycloak/ /opt/keycloak/
COPY start.sh /opt/hr/start.sh
# The same for every installation. The compose files add addresses and secrets.
# Argon2 has the strength of the v1.0.x password hashes.
ENV KC_BOOTSTRAP_ADMIN_CLIENT_ID=hr-bootstrap \
    KC_HTTP_ENABLED=true \
    KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true \
    KC_SPI_PASSWORD_HASHING__ARGON2__MEMORY=19456 \
    KC_SPI_PASSWORD_HASHING__ARGON2__ITERATIONS=2 \
    KC_SPI_PASSWORD_HASHING__ARGON2__PARALLELISM=1
# The image has no curl. Port 9000 is Keycloak's management port.
HEALTHCHECK --interval=10s --timeout=5s --retries=6 --start-period=180s --start-interval=2s \
  CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/9000; printf 'GET /auth/health/ready HTTP/1.0\\r\\nHost:localhost\\r\\n\\r\\n' >&3; grep -q '200 OK' <&3"]
ENTRYPOINT ["bash", "/opt/hr/start.sh"]
CMD ["start", "--optimized"]
