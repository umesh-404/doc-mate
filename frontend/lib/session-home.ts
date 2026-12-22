import type { Role } from "@/lib/api/types";

export function homeFor(role: Role): string {
  if (role === "doctor") return "/doctor";
  if (role === "admin") return "/admin";
  return "/reception";
}
