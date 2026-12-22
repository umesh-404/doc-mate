"use client";

/**
 * Last-resort boundary: replaces the root layout, so it cannot use the app's
 * providers, fonts or dictionaries. Plain English, system font, inline styles.
 */
export default function GlobalError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <html lang="en">
      <body style={{ fontFamily: "system-ui, sans-serif", margin: 0, background: "#f7f5f0", color: "#1a1d21" }}>
        <main style={{ maxWidth: 560, margin: "15vh auto", padding: "0 16px", lineHeight: 1.5 }}>
          <h1 style={{ fontSize: 24, fontWeight: 600 }}>Doc-mate stopped working</h1>
          <p>Your data on the server is safe. Unsent changes on this device are kept.</p>
          <p>Reload the page. If it happens again, note the reference and tell the IT desk.</p>
          {error.digest ? <p style={{ fontFamily: "monospace", fontSize: 13, color: "#5c6066" }}>Reference: {error.digest}</p> : null}
          <button
            type="button"
            onClick={reset}
            style={{ marginTop: 12, height: 36, padding: "0 16px", borderRadius: 6, border: 0, background: "#0b5c57", color: "#fff", font: "inherit", cursor: "pointer" }}
          >
            Reload
          </button>
        </main>
      </body>
    </html>
  );
}
