import { Suspense } from "react";
import { PatientList } from "@/components/screens/PatientList";

export default function ReceptionPatients() {
  return (
    <Suspense>
      <PatientList basePath="/reception/patients" canCreate />
    </Suspense>
  );
}
