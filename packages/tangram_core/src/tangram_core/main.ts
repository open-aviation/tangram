import { createApp } from "vue";
import App from "./App.vue";
import "maplibre-gl/dist/maplibre-gl.css";
import "./user.css";

// NOTE: since maplibre 5.11, omitting the glyphs property in map_styles
// enables local font rendering through the builtin tinysdf library in
// glyph_manager.ts and font_face_manager.ts
// we also provide them through dist-frontend/assets
import "@fontsource/inconsolata/400.css";
import "@fontsource/inconsolata/700.css";
import "@fontsource/roboto-condensed/400.css";
import "@fontsource/roboto-condensed/400-italic.css";
import "@fontsource/roboto-condensed/500.css";
import "@fontsource/roboto-condensed/700.css";
import "@fontsource/inter/400.css";
import "@fontsource/b612/400.css";
import "@fontsource/b612/400-italic.css";
import "@fontsource/b612/700.css";

createApp(App).mount("#app");
