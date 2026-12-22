import { PatientRecordScreen } from "@/components/screens/PatientRecord";

export default async function ReceptionPatient(props: { params: Promise<{ id: string }> }) {
  const { id } = await props.params;
  return <PatientRecordScreen id={id} />;
}
