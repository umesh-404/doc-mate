import { Suspense } from "react";
import { ChangePassword } from "@/components/screens/ChangePassword";

export default function PasswordPage() {
  return (
    <Suspense>
      <ChangePassword />
    </Suspense>
  );
}
