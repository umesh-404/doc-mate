import { Suspense } from "react";
import { PatientList } from "@/components/screens/PatientList";

export default function DoctorPatients() {
  return (
    <Suspense>
      <PatientList basePath="/doctor/patients" canCreate={false} />
    </Suspense>
  );
}
