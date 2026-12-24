"use server";

import { Role } from "@/contracts/auth";
import {
  createEmployeeLoginActionSchema,
  createEmployeeSchema,
  resetEmployeePasswordSchema,
  terminateEmployeeSchema,
  updateEmployeeActionSchema,
} from "@/lib/validation/employee";
import type {
  CreateEmployeeResult,
  CredentialsResult,
  EmployeeDetail,
} from "@/contracts/employee";
import * as api from "@/generated/api";
import { defineAction } from "@/server/action";
import { revalidateApp } from "@/server/revalidate";
import { callApi } from "@/server/api";

export const createEmployee = defineAction({
  role: Role.HR_ADMIN,
  schema: createEmployeeSchema,
  handler: async (_actor, body) => {
    const result = await callApi<CreateEmployeeResult>((client) =>
      api.createEmployee({ client, body }),
    );
    revalidateApp();
    return result;
  },
});

export const updateEmployee = defineAction({
  role: Role.HR_ADMIN,
  schema: updateEmployeeActionSchema,
  handler: async (_actor, { id, ...body }) => {
    const employee = await callApi<EmployeeDetail>((client) =>
      api.updateEmployee({ client, path: { id }, body }),
    );
    revalidateApp();
    return employee;
  },
});

export const terminateEmployee = defineAction({
  role: Role.HR_ADMIN,
  schema: terminateEmployeeSchema,
  handler: async (_actor, { id }) => {
    const employee = await callApi<EmployeeDetail>((client) =>
      api.terminateEmployee({ client, path: { id } }),
    );
    revalidateApp();
    return employee;
  },
});

export const createEmployeeLogin = defineAction({
  role: Role.HR_ADMIN,
  schema: createEmployeeLoginActionSchema,
  handler: async (_actor, { id, ...body }) => {
    const result = await callApi<CredentialsResult>((client) =>
      api.createEmployeeLogin({ client, path: { id }, body }),
    );
    revalidateApp();
    return result;
  },
});

export const resetEmployeePassword = defineAction({
  role: Role.HR_ADMIN,
  schema: resetEmployeePasswordSchema,
  handler: async (_actor, { id }) => {
    const result = await callApi<CredentialsResult>((client) =>
      api.resetEmployeePassword({ client, path: { id } }),
    );
    revalidateApp();
    return result;
  },
});
