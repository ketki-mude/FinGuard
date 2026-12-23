import { Approvals } from "@/components/approvals";
import { RequireSignIn } from "@/components/session";

export default function Page() {
  return <RequireSignIn><Approvals /></RequireSignIn>;
}
