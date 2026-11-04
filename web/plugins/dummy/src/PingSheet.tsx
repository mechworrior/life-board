import { useState } from "react";

export default function PingSheet() {
  const [note, setNote] = useState("");
  const [sent, setSent] = useState(false);
  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        setSent(true);
      }}
    >
      <label className="block space-y-1 text-sm">
        <span>Note</span>
        <input
          className="w-full rounded-md border px-3 py-2"
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
      </label>
      <button
        type="submit"
        className="rounded-md bg-neutral-900 px-4 py-2 text-sm text-white"
      >
        Send
      </button>
      {sent && <p role="status">Ping sent</p>}
    </form>
  );
}
