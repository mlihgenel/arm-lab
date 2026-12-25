import hooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

const only = (files, ...layers) => ({
  files: [files],
  ignores: ["**/*.test.*"],
  rules: {
    "no-restricted-imports": ["error", { patterns: layers.map((layer) => ({
      group: [`**/${layer}/**`, `../${layer}`],
      message: `This layer must not depend on ${layer}/ (pages > shell, stage > ui, state > api).`,
    })) }],
  },
});

export default tseslint.config(
  { ignores: ["node_modules", "src/api/types.gen.ts", "test-results", "playwright-report"] },
  ...tseslint.configs.recommended,
  hooks.configs.flat.recommended,
  { rules: { "max-lines": ["error", 400] } },
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["**/*.test.*"],
    rules: {
      "no-restricted-syntax": ["error", {
        selector: "Literal[value=/^(shoulder|elbow|wrist)_/]",
        message: "Joint names come from GET /api/robot.",
      }],
      "no-restricted-globals": ["error", "alert", "confirm", "prompt"],
    },
  },
  only("src/ui/**", "api", "state", "shell", "stage", "pages"),
  only("src/api/**", "state", "shell", "stage", "pages", "ui"),
  only("src/state/**", "shell", "stage", "pages", "ui"),
  only("src/shell/**", "stage", "pages"),
  only("src/stage/**", "pages"),
);
