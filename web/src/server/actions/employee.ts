"use server";

import { Role } from "@/contracts/auth";
import {
  createEmployeeLoginActionSchema,
  createEmployeeSchema,
  resetEmployeePasswordSchema,
  terminateEmployeeSchema,
  updateEmployeeActionSchema,
} from "@/lib/validation/employee";
import { defineAction } from "@/server/action";
import { revalidateApp } from "@/server/revalidate";
import { employeeService } from "@/server/employee/service";

export const createEmployee = defineAction({
  role: Role.HR_ADMIN,
  schema: createEmployeeSchema,
  handler: async (actor, input) => {
    const result = await employeeService.createEmployee(actor, input);
    revalidateApp();
    return result;
  },
});

export const updateEmployee = defineAction({
  role: Role.HR_ADMIN,
  schema: updateEmployeeActionSchema,
  handler: async (actor, { id, ...fields }) => {
    const employee = await employeeService.updateEmployee(actor, id, fields);
    revalidateApp();
    return employee;
  },
});

export const terminateEmployee = defineAction({
  role: Role.HR_ADMIN,
  schema: terminateEmployeeSchema,
  handler: async (actor, { id }) => {
    const employee = await employeeService.terminateEmployee(actor, id);
    revalidateApp();
    return employee;
  },
});

export const createEmployeeLogin = defineAction({
  role: Role.HR_ADMIN,
  schema: createEmployeeLoginActionSchema,
  handler: async (actor, { id, ...input }) => {
    const credentials = await employeeService.createEmployeeLogin(
      actor,
      id,
      input,
    );
    revalidateApp();
    return credentials;
  },
});

export const resetEmployeePassword = defineAction({
  role: Role.HR_ADMIN,
  schema: resetEmployeePasswordSchema,
  handler: async (actor, { id }) =>
    employeeService.resetEmployeePassword(actor, id),
});
