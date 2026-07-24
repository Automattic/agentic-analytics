/**
 * Agentic Analytics plugin for OpenCode.ai
 *
 * Registers the plugin's skills directory with OpenCode's native skill
 * discovery via the config hook. No bootstrap injection is needed: the
 * skills are self-contained flows triggered by their own descriptions
 * ("run the staircase report", "set up agentic analytics", ...).
 */

import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export const AgenticAnalyticsPlugin = async () => {
  const skillsDir = path.resolve(__dirname, '../../skills');

  return {
    // Inject the skills path into live config so OpenCode discovers the
    // plugin's skills without manual symlinks or config file edits.
    config: async (config) => {
      config.skills = config.skills || {};
      config.skills.paths = config.skills.paths || [];
      if (!config.skills.paths.includes(skillsDir)) {
        config.skills.paths.push(skillsDir);
      }
    },
  };
};
