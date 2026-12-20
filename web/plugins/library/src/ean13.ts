// Test helper: renders EAN-13 barcodes into an RGBA buffer for a real decode.

const L = [
  "0001101",
  "0011001",
  "0010011",
  "0111101",
  "0100011",
  "0110001",
  "0101111",
  "0111011",
  "0110111",
  "0001011",
];
const G = [
  "0100111",
  "0110011",
  "0011011",
  "0100001",
  "0011101",
  "0111001",
  "0000101",
  "0010001",
  "0001001",
  "0010111",
];
const R = L.map((p) => [...p].map((b) => (b === "1" ? "0" : "1")).join(""));
// Which of the six left digits use the G set, by the first digit.
const PARITY = [
  "LLLLLL",
  "LLGLGG",
  "LLGGLG",
  "LLGGGL",
  "LGLLGG",
  "LGGLLG",
  "LGGGLL",
  "LGLGLG",
  "LGLGGL",
  "LGGLGL",
];

export function withCheck(first12: string): string {
  let total = 0;
  for (let i = 0; i < 12; i++) {
    total += Number(first12[i]) * (i % 2 === 0 ? 1 : 3);
  }
  return first12 + String((10 - (total % 10)) % 10);
}

function modules(code: string): string {
  const parity = PARITY[Number(code[0])] as string;
  let bits = "101";
  for (let i = 0; i < 6; i++) {
    const set = parity[i] === "L" ? L : G;
    bits += set[Number(code[i + 1])];
  }
  bits += "01010";
  for (let i = 7; i < 13; i++) bits += R[Number(code[i])];
  return `${bits}101`;
}

export interface Rgba {
  data: Uint8ClampedArray;
  width: number;
  height: number;
}

// Codes stacked top to bottom, each `px` px per module, with quiet zones.
export function renderEan13(codes: string[], px = 3): Rgba {
  const quiet = 12 * px;
  const barH = 60 * px;
  const width = quiet * 2 + 95 * px;
  const height = codes.length * (barH + quiet) + quiet;
  const data = new Uint8ClampedArray(width * height * 4).fill(255);
  codes.forEach((code, n) => {
    const top = quiet + n * (barH + quiet);
    [...modules(code)].forEach((bit, m) => {
      if (bit !== "1") return;
      for (let y = top; y < top + barH; y++) {
        for (let x = quiet + m * px; x < quiet + (m + 1) * px; x++) {
          const i = (y * width + x) * 4;
          data[i] = data[i + 1] = data[i + 2] = 0;
        }
      }
    });
  });
  return { data, width, height };
}
