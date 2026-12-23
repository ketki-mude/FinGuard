import { Chat } from "@/components/chat";
import { RequireSignIn } from "@/components/session";

export default function Page() {
  return <RequireSignIn><Chat /></RequireSignIn>;
}
