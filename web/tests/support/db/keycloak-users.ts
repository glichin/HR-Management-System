import type pg from "pg";

import { KEYCLOAK_CLIENT_SECRET, KEYCLOAK_URL } from "../env";
import { users, type TestUser } from "../users";

const REALM_USERS = `${KEYCLOAK_URL}/admin/realms/hr/users`;

async function request(url: string, init: RequestInit): Promise<Response> {
  const res = await fetch(url, init);
  if (!res.ok) {
    throw new Error(`${init.method} ${url}: ${res.status} ${await res.text()}`);
  }
  return res;
}

/** The API's own service account, which may manage users and nothing else. */
async function adminHeaders(): Promise<Record<string, string>> {
  const res = await request(
    `${KEYCLOAK_URL}/realms/hr/protocol/openid-connect/token`,
    {
      method: "POST",
      body: new URLSearchParams({
        grant_type: "client_credentials",
        client_id: "hr-api",
        client_secret: KEYCLOAK_CLIENT_SECRET,
      }),
    },
  );
  const { access_token } = (await res.json()) as { access_token: string };
  return {
    authorization: `Bearer ${access_token}`,
    "content-type": "application/json",
  };
}

/**
 * Gives every test user a login in the test stack's Keycloak. Users left from
 * an earlier run are replaced, so passwords and lockouts start fresh.
 */
export async function resetKeycloakUsers(client: pg.Client): Promise<void> {
  const headers = await adminHeaders();
  const existing = (await (
    await request(`${REALM_USERS}?max=1000`, { method: "GET", headers })
  ).json()) as { id: string }[];
  for (const { id } of existing) {
    await request(`${REALM_USERS}/${id}`, { method: "DELETE", headers });
  }

  for (const user of Object.values<TestUser>(users)) {
    const res = await request(REALM_USERS, {
      method: "POST",
      headers,
      body: JSON.stringify({
        username: user.username,
        enabled: !user.disabled,
        credentials: [
          {
            type: "password",
            value: user.password,
            temporary: user.mustChangePassword ?? false,
          },
        ],
      }),
    });
    const id = res.headers.get("location")?.split("/").pop();
    const { rowCount } = await client.query(
      "UPDATE users SET keycloak_user_id = $1 WHERE username = $2",
      [id, user.username],
    );
    if (rowCount !== 1) throw new Error(`No user ${user.username}`);
  }
}
