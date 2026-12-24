import { Icon } from "./icons";

export function Brand() {
  return (
    <div className="brand">
      <span className="logo"><Icon name="shield" size={22} /></span>
      <span><strong>FinGuard</strong><span>Security Console</span></span>
    </div>
  );
}
