// Applies the realm through the admin API, as the planned `setup` job would.
import { admin, bootstrapToken, check, finish, must } from "./lib.ts";

const t = await bootstrapToken();
const realm = {
  realm: "hr",
  enabled: true,
  sslRequired: "external",
  registrationAllowed: false,
  resetPasswordAllowed: false,
  rememberMe: false,
  loginWithEmailAllowed: false,
  duplicateEmailsAllowed: true,
  editUsernameAllowed: false,
  passwordPolicy: "length(8) and maxLength(128) and notUsername(undefined)",
  bruteForceProtected: true,
  failureFactor: 20,
  waitIncrementSeconds: 30,
  maxFailureWaitSeconds: 900,
  // Default 1000 ms: two failures within a second lock the user for 60 s,
  // long before the 20 failures ADR-0013 asks for.
  quickLoginCheckMilliSeconds: 0,
  // Default MULTIPLE keeps the wait at 30 s until failure 40, then 60 s, and so on.
  bruteForceStrategy: "LINEAR",
  maxDeltaTimeSeconds: 900,
  ssoSessionIdleTimeout: 604800,
  ssoSessionMaxLifespan: 604800,
  eventsEnabled: true,
  enabledEventTypes: ["LOGIN", "LOGIN_ERROR", "UPDATE_PASSWORD", "UPDATE_CREDENTIAL", "CODE_TO_TOKEN", "CODE_TO_TOKEN_ERROR"],
};
const exists = (await admin(t, "GET", "/hr")).ok;
await must(exists ? await admin(t, "PUT", "/hr", realm) : await admin(t, "POST", "", realm));

// Username only: everything else optional and editable by admins only.
const profile = await must(await admin(t, "GET", "/hr/users/profile"));
for (const a of profile.attributes) {
  if (a.name === "username") continue;
  delete a.required;
  a.permissions = { view: ["admin"], edit: ["admin"] };
}
await must(await admin(t, "PUT", "/hr/users/profile", profile));

const clients = [
  {
    clientId: "hr-api",
    secret: process.env.API_CLIENT_SECRET,
    publicClient: false,
    standardFlowEnabled: true,
    directAccessGrantsEnabled: false,
    serviceAccountsEnabled: false,
    redirectUris: ["https://hr.proof.test/spike/callback", "http://localhost:18000/spike/callback"],
    attributes: { "pkce.code.challenge.method": "S256" },
  },
  {
    clientId: "hr-setup",
    secret: process.env.SETUP_CLIENT_SECRET,
    publicClient: false,
    standardFlowEnabled: false,
    directAccessGrantsEnabled: false,
    serviceAccountsEnabled: true,
    fullScopeAllowed: false,
    attributes: { "access.token.lifespan": "3600" },
  },
];
for (const c of clients) {
  const [old] = await must(await admin(t, "GET", `/hr/clients?clientId=${c.clientId}`));
  await must(old ? await admin(t, "PUT", `/hr/clients/${old.id}`, { ...old, ...c }) : await admin(t, "POST", "/hr/clients", c));
}
const id = async (clientId: string) => (await must(await admin(t, "GET", `/hr/clients?clientId=${clientId}`)))[0].id;
const sa = await must(await admin(t, "GET", `/hr/clients/${await id("hr-setup")}/service-account-user`));
const rm = await id("realm-management");
const roles = (await must(await admin(t, "GET", `/hr/clients/${rm}/roles`))).filter((r: any) => ["manage-users", "view-events"].includes(r.name));
await must(await admin(t, "POST", `/hr/users/${sa.id}/role-mappings/clients/${rm}`, roles));
// A client without full scope passes on only the roles mapped to it.
await must(await admin(t, "POST", `/hr/clients/${await id("hr-setup")}/scope-mappings/clients/${rm}`, roles));
// Since 26.8 the admin API refuses tokens (401) without this client scope.
const scope = (await must(await admin(t, "GET", "/hr/client-scopes"))).find((s: any) => s.name === "kc-admin-api");
await must(await admin(t, "PUT", `/hr/clients/${await id("hr-setup")}/default-client-scopes/${scope.id}`));

// Built-in clients we do not use. admin-cli is public and allows direct
// password grants by default, which would bypass the login page.
for (const c of ["admin-cli", "account", "account-console", "security-admin-console"]) {
  await must(await admin(t, "PUT", `/hr/clients/${await id(c)}`, { clientId: c, enabled: false, directAccessGrantsEnabled: false }));
}
check("realm, user profile and clients applied", roles.length === 2);
finish();
