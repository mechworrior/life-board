import fitness from "@lifeboard/plugin-fitness";
import food from "@lifeboard/plugin-food";
import github from "@lifeboard/plugin-github";
import library from "@lifeboard/plugin-library";
import type { WebPlugin } from "./plugin";

export const plugins: WebPlugin[] = [library, github, food, fitness];
