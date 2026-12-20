import js from "@eslint/js";
import tseslint from "typescript-eslint";

export default tseslint.config(
  {
    ignores: [
      "**/node_modules/**",
      "**/dist/**",
      "**/build/**",
      "**/.expo/**",
      "backend/**",
      "docs/**",
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.strict,
);
