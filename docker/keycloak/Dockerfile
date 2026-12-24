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
ENTRYPOINT ["/opt/keycloak/bin/kc.sh"]
CMD ["start", "--optimized"]
