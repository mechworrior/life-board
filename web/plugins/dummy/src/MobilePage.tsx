import { useHello } from "./useHello";

export default function MobilePage() {
  const { message, failed } = useHello();
  return (
    <p className="text-base">
      {failed ? "Could not load the message." : (message ?? "Loading...")}
    </p>
  );
}
