import { USERNAME_PATTERN } from "@/contracts";
import { TextField } from "@/components/forms/form-field";

export function UsernameField({ className }: { className?: string }) {
  return (
    <TextField
      name="username"
      label="Username"
      pattern={USERNAME_PATTERN.replace(/^\^|\$$/g, "")}
      minLength={3}
      maxLength={30}
      autoCapitalize="none"
      spellCheck={false}
      autoComplete="off"
      className={className}
      description="3–30 lower-case letters, digits, dots or underscores. Leave blank to use first.last. A temporary password is generated and shown once after saving."
    />
  );
}
