// Finds the Claude Code skills on this computer, so a stage can be made from a skill.
// A skill is a folder with a SKILL.md file. Its front matter has "name" and "description".
//
// Where it looks:
//   ~/.claude/skills/<skill>/SKILL.md                     personal skills
//   <project>/.claude/skills/<skill>/SKILL.md            project skills (the projects of
//                                                          the tickets, and the added folders)
//   <folder>/skills/<skill>/SKILL.md, <folder>/<skill>/SKILL.md, <folder>/SKILL.md
//   ~/.claude/plugins/**/skills/<skill>/SKILL.md          plugin skills ("plugin:skill")
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

const decoder = new TextDecoder();
const MAX_FILE = 256 * 1024;

function children(path) {
    const out = [];
    try {
        const en = Gio.File.new_for_path(path).enumerate_children('standard::name,standard::type',
            Gio.FileQueryInfoFlags.NONE, null);
        let info;
        while ((info = en.next_file(null)) && out.length < 500) {
            if (info.get_file_type() === Gio.FileType.DIRECTORY)
                out.push(info.get_name());
        }
        en.close(null);
    } catch {
        // The folder does not exist or cannot be read.
    }
    return out.sort();
}

function readFile(path) {
    try {
        const file = Gio.File.new_for_path(path);
        if (file.query_info('standard::size', Gio.FileQueryInfoFlags.NONE, null).get_size() > MAX_FILE)
            return null;
        return decoder.decode(file.load_contents(null)[1]);
    } catch {
        return null;
    }
}

function unquote(value) {
    const v = value.trim();
    if (v.length >= 2 && ((v[0] === '"' && v.endsWith('"')) || (v[0] === "'" && v.endsWith("'"))))
        return v.slice(1, -1).replace(/\\"/g, '"');
    return v;
}

// The YAML front matter of a SKILL.md, simple form: "key: value", quoted values,
// and folded values ("key: >" or "key: |" with indented lines after it).
export function frontMatter(textIn) {
    const lines = textIn.replace(/^﻿/, '').split(/\r?\n/);
    if (lines[0]?.trim() !== '---')
        return {};
    const out = {};
    let key = null;
    for (let i = 1; i < lines.length; i++) {
        const line = lines[i];
        if (line.trim() === '---')
            break;
        const m = /^([A-Za-z0-9_-]+):\s*(.*)$/.exec(line);
        if (m) {
            key = m[1];
            out[key] = /^[>|][-+]?$/.test(m[2].trim()) ? '' : unquote(m[2]);
        } else if (key && /^\s+\S/.test(line)) {
            out[key] = `${out[key]} ${line.trim()}`.trim();
        }
    }
    return out;
}

function skillAt(path, source, plugin = '') {
    const textIn = readFile(path);
    if (textIn === null)
        return null;
    const fm = frontMatter(textIn);
    const folder = GLib.path_get_basename(GLib.path_get_dirname(path));
    const name = (fm.name || folder).trim();
    return {
        name: plugin ? `${plugin}:${name}` : name,
        description: (fm.description ?? '').trim(),
        path,
        source,
        userInvoked: /^(true|yes)$/i.test(fm['disable-model-invocation'] ?? ''),
    };
}

function addFolderSkills(found, dir, source, plugin = '') {
    for (const name of children(dir)) {
        const path = GLib.build_filenamev([dir, name, 'SKILL.md']);
        if (GLib.file_test(path, GLib.FileTest.EXISTS))
            found.push(skillAt(path, source, plugin));
    }
}

function pluginName(root) {
    for (const rel of ['.claude-plugin/plugin.json', 'plugin.json']) {
        const textIn = readFile(GLib.build_filenamev([root, rel]));
        try {
            const name = JSON.parse(textIn ?? '').name;
            if (typeof name === 'string' && name)
                return name;
        } catch {
            // no plugin.json
        }
    }
    return GLib.path_get_basename(root);
}

// The "skills" folders under ~/.claude/plugins (marketplaces and the plugin cache).
function pluginSkills(found) {
    const base = GLib.build_filenamev([GLib.get_home_dir(), '.claude', 'plugins']);
    const walk = (dir, depth) => {
        if (depth > 6)
            return;
        for (const name of children(dir)) {
            if (name === 'node_modules' || name === '.git')
                continue;
            const path = GLib.build_filenamev([dir, name]);
            if (name === 'skills')
                addFolderSkills(found, path, 'Plugin', pluginName(dir));
            else
                walk(path, depth + 1);
        }
    };
    walk(base, 0);
}

// All skills, sorted by name. projectDirs: the folders of projects (repos).
export function findSkills(projectDirs = []) {
    const found = [];
    addFolderSkills(found, GLib.build_filenamev([GLib.get_home_dir(), '.claude', 'skills']), 'Personal');
    for (const dir of new Set(projectDirs)) {
        if (!dir || !GLib.path_is_absolute(dir))
            continue;
        const source = GLib.path_get_basename(dir);
        addFolderSkills(found, GLib.build_filenamev([dir, '.claude', 'skills']), source);
        addFolderSkills(found, GLib.build_filenamev([dir, 'skills']), source);
        addFolderSkills(found, dir, source);
        const own = GLib.build_filenamev([dir, 'SKILL.md']);
        if (GLib.file_test(own, GLib.FileTest.EXISTS))
            found.push(skillAt(own, source));
    }
    pluginSkills(found);

    // The same skill can be in a marketplace folder and in the plugin cache. Keep one.
    const byKey = new Map();
    for (const s of found.filter(Boolean)) {
        const key = `${s.source === 'Plugin' ? 'plugin' : s.path}:${s.name}`;
        const old = byKey.get(key);
        if (!old || (s.path.includes('/cache/') && !old.path.includes('/cache/')))
            byKey.set(key, s);
    }
    return [...byKey.values()].sort((a, b) => a.name.localeCompare(b.name));
}

// "grill-me" -> "Grill me"
export function titleFromSkill(name) {
    const base = String(name).split(':').pop().replace(/[-_]+/g, ' ').trim();
    return base ? base[0].toUpperCase() + base.slice(1) : '';
}

// The first sentence of a description, for the short stage description.
export function shortDescription(description) {
    const d = String(description).trim();
    const m = /^(.{10,200}?[.!?])(\s|$)/.exec(d);
    return (m ? m[1] : d).slice(0, 200);
}
