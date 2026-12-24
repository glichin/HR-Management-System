/** The change is saved, but Keycloak did not confirm it. */
export function LoginNotReady() {
  return (
    <p
      role="status"
      className="rounded-lg border border-warning/40 bg-warning/5 px-4 py-3 text-sm"
    >
      The login is not ready yet, so the employee can&apos;t sign in. Reset the
      password to finish it.
    </p>
  );
}
