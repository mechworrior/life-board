import { useHello } from "./useHello";

export default function Page() {
  const { message, failed } = useHello();
  return (
    <section className="space-y-2">
      <h2 className="text-xl font-semibold">Dummy</h2>
      <p>
        {failed ? "Could not load the message." : (message ?? "Loading...")}
      </p>
    </section>
  );
}
