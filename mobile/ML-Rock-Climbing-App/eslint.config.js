// https://docs.expo.dev/guides/using-eslint/
const { defineConfig } = require('eslint/config');
const expoConfig = require("eslint-config-expo/flat");

module.exports = defineConfig([
  expoConfig,
  {
    // Generated folders (same list as .prettierignore), so a local
    // `npm run lint` matches CI's clean checkout.
    ignores: ["dist/*", ".expo/*", ".expo-shared/*", "web-build/*", "android/*", "ios/*", "expo-env.d.ts"],
  }
]);
