import { Audit } from "@/components/audit";
import { RequireSignIn } from "@/components/session";

export default function Page() {
  return <RequireSignIn><Audit /></RequireSignIn>;
}
