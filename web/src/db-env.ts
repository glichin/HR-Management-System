import { z } from "zod";

// Compose passes an unset optional variable as "".
const emptyIsUnset = (v: unknown) => (v === "" ? undefined : v);
const text = z.preprocess(emptyIsUnset, z.string().optional());

export const dbSchema = z.object({
  NODE_ENV: z
    .enum(["development", "test", "production"])
    .default("development"),

  // One URL, for development and tests. Compose sets APP_DB_* instead.
  DATABASE_URL: z.preprocess(
    emptyIsUnset,
    z
      .url()
      .refine((v) => /^postgres(ql)?:\/\//.test(v), {
        message: "DATABASE_URL must be a postgres:// or postgresql:// URL",
      })
      .optional(),
  ),
  APP_DB_HOST: text,
  APP_DB_PORT: z.preprocess(
    emptyIsUnset,
    z.coerce.number().int().min(1).max(65_535).default(5432),
  ),
  APP_DB_NAME: text,
  APP_DB_USER: text,
  APP_DB_PASSWORD: text,
  APP_DB_SSLMODE: z.preprocess(
    emptyIsUnset,
    z.enum(["disable", "prefer", "require", "verify-full"]).default("prefer"),
  ),
  // A PEM file for verify-full. Without it, the public CAs are trusted.
  APP_DB_SSL_CA: text,

  LOG_LEVEL: z
    .enum(["fatal", "error", "warn", "info", "debug", "trace"])
    .default("info"),
});

function shouldSkipValidation(): boolean {
  const flag = process.env.SKIP_ENV_VALIDATION;
  if (flag !== "1" && flag !== "true") return false;

  const isBuild = process.env.NEXT_PHASE === "phase-production-build";
  const isVitest = process.env.VITEST === "true";
  if (isBuild || isVitest) return true;

  console.warn(
    [
      "",
      "!!! ================================================================ !!!",
      "!!! SKIP_ENV_VALIDATION is set at RUNTIME. It is only honoured during !!!",
      "!!! `next build`. Ignoring it and validating the environment anyway.  !!!",
      "!!! Remove SKIP_ENV_VALIDATION from this deployment's environment.    !!!",
      "!!! ================================================================ !!!",
      "",
    ].join("\n"),
  );
  return false;
}

export function parseEnvWith<S extends z.ZodType>(schema: S): z.infer<S> {
  if (shouldSkipValidation()) {
    return process.env as unknown as z.infer<S>;
  }
  const parsed = schema.safeParse(process.env);
  if (!parsed.success) {
    const issues = parsed.error.issues
      .map((i) => `  - ${i.path.join(".") || "(root)"}: ${i.message}`)
      .join("\n");
    throw new Error(`Invalid environment variables:\n${issues}`);
  }
  return parsed.data;
}

export type DbEnv = z.infer<typeof dbSchema>;

export const dbEnv: DbEnv = parseEnvWith(
  dbSchema.superRefine((e, ctx) => {
    const problem = (name: keyof DbEnv, message: string) =>
      ctx.addIssue({ code: "custom", path: [name], message });
    if (!e.APP_DB_HOST) {
      if (!e.DATABASE_URL) {
        problem(
          "DATABASE_URL",
          "Set it, or APP_DB_HOST and the other APP_DB_*",
        );
      }
      return;
    }
    for (const name of [
      "APP_DB_NAME",
      "APP_DB_USER",
      "APP_DB_PASSWORD",
    ] as const) {
      if (!e[name]) problem(name, "Required with APP_DB_HOST");
    }
    if (e.APP_DB_SSL_CA && e.APP_DB_SSLMODE !== "verify-full") {
      problem("APP_DB_SSL_CA", "Needs APP_DB_SSLMODE=verify-full");
    }
  }),
);
