/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // Strict palette — black / dark-gray / white / clinical blue. Nothing else.
        panel: "#0A0A0A",
        clinical: "#2563EB",
      },
      fontFamily: {
        mono: ["ui-monospace", "Cascadia Code", "Consolas", "monospace"],
      },
    },
  },
  plugins: [],
};
