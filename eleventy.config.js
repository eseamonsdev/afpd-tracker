import { validateOriginalTranscripts } from "./lib/radio-transcript-schema.js";
import { withProfileRadioIdentifiers } from "./lib/profile-radio-identifiers.js";
import { buildOfficerAssociations } from "./lib/build-officer-associations.js";
import fs from "node:fs";
import { validateProfileTabs } from "./lib/profile-tabs.js";
import { sortUpdates } from "./lib/sort-updates.js";
import { profileAlternateNames, profileDisplayName } from "./lib/profile-alternate-names.js";
import { cleanRadioExcerpts } from "./lib/clean-radio-excerpts.js";
import { buildRadioExcerpt } from "./lib/build-radio-excerpt.js";
import { excerptUrl, validateRadioExcerptIdentities } from "./lib/radio-excerpt-identity.js";
import { customTemplatePath } from "./lib/custom-template-path.js";
import { documentSitemapPaths } from "./lib/build-document-sitemap.js";
import { buildRadioIndex } from "./lib/build-radio-index.js";
import { buildRadioTranscripts } from "./lib/build-radio-transcripts.js";
import { buildLaw2RadioIndex } from "./lib/build-law-2-radio-index.js";
import { excludedFromDiscovery } from "./lib/discovery-exclusions.js";
import { loadJsonFiles } from "./lib/data/load-json-files.js";
import { buildByID } from "./lib/data/build-by-id.js";
import { resolveRefs } from "./lib/data/resolve-refs.js";
import { readCsv } from "./lib/data/read-csv.js";

const currencyFormatter = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2
});

export default function (eleventyConfig) {
  eleventyConfig.addFilter("siteOfficerPhotoUrl", value =>
    typeof value === "string" ? value.replace(/^https:\/\/media\.afpd-accountability\.com(?=\/officer-photos\/)/, "") : value);
  validateOriginalTranscripts();
  buildOfficerAssociations();
  eleventyConfig.addWatchTarget("./data/officer-association-evidence.json");
  eleventyConfig.addWatchTarget("./data/officer-call-sign-assignments.json");
  eleventyConfig.addWatchTarget("./data/production-officer-association-baseline.json");
  eleventyConfig.on("eleventy.before", () => {
    // Remove the former generated review page from existing local build directories.
    fs.rmSync("public/officer-association-review.html", { force: true });
    // Remove the retired admin radio IDs page from incremental builds.
    fs.rmSync("public/admin/radio-ids", { recursive: true, force: true });
    // Radio talkgroups share /police-radio/.
    fs.rmSync("public/law-2-radio", { recursive: true, force: true });
    buildOfficerAssociations();
  });
  eleventyConfig.addFilter("sortUpdates", sortUpdates);
  eleventyConfig.addFilter("profileAlternateNames", profileAlternateNames);
  eleventyConfig.addFilter("profileDisplayName", profileDisplayName);
  eleventyConfig.on("eleventy.after", cleanRadioExcerpts);
  eleventyConfig.addFilter("radioExcerpt", buildRadioExcerpt);
  eleventyConfig.addFilter("excerptUrl", excerptUrl);
  eleventyConfig.on("eleventy.before", () => validateRadioExcerptIdentities());
  eleventyConfig.addFilter("customTemplatePath", customTemplatePath);
  eleventyConfig.addGlobalData("documentSitemapPaths", () => documentSitemapPaths());
  eleventyConfig.addGlobalData("officerRadioProfiles", () =>
    JSON.parse(fs.readFileSync("public/records/openmhz/officer-associations.json", "utf8")).profiles);
  eleventyConfig.addGlobalData("sharedRadioUse", () =>
    JSON.parse(fs.readFileSync("public/records/openmhz/officer-associations.json", "utf8")).shared_radio_use ?? {});
  eleventyConfig.addWatchTarget("./public/records/**/*.pdf");
  // Include generated HTML pages; templates may opt out with sitemap: false.
  eleventyConfig.addFilter("sitemapPages", (pages) => {
    return pages
      .filter((page) => page.url && page.outputPath?.endsWith(".html") && page.data.sitemap !== false && !excludedFromDiscovery(page.url))
      .sort((a, b) => a.url.localeCompare(b.url));
  });

  eleventyConfig.addFilter("formatArticleDate", (value) => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return value || "";
    return new Intl.DateTimeFormat("en-US", {
      month: "long", day: "numeric", year: "numeric", timeZone: "UTC"
    }).format(new Date(`${value}T00:00:00Z`));
  });
  eleventyConfig.on("eleventy.before", () => {
    const index = buildRadioIndex();
    buildRadioTranscripts(index);
    buildRadioTranscripts(buildRadioIndex("public/records/openmhz", 6036));
    buildLaw2RadioIndex();
  });
  eleventyConfig.addWatchTarget("./data/law-2-radio-days.json");
  eleventyConfig.addWatchTarget("./data/discovery-exclusions.json");
  eleventyConfig.addWatchTarget("./public/records/openmhz/**/calls.json");
  eleventyConfig.addFilter("readCsv", readCsv);

  eleventyConfig.addFilter("publishedSections", (sections) => {
    if (!Array.isArray(sections)) {
      return [];
    }

    return sections.filter((section) => section?.published !== false);
  });

  eleventyConfig.addFilter("formatCurrency", (value) => {
    if (value === null || value === undefined) {
      return "";
    }

    const text = String(value).trim();

    if (text === "") {
      return "";
    }

    const number = Number(text);

    if (!Number.isFinite(number)) {
      return value;
    }

    return currencyFormatter.format(number);
  });

  eleventyConfig.addGlobalData("root", () => {
    const loadedSourceFiles = loadJsonFiles("./data/sources");
    const loadedEntityFiles = loadJsonFiles("./data/entities");

    const byID = buildByID([
      ...loadedSourceFiles,
      ...loadedEntityFiles
    ]);

    let root;

    try {
      const json = fs.readFileSync("./root.json", "utf8");
      root = JSON.parse(json);
    } catch (error) {
      throw new Error(`Unable to load root.json: ${error.message}`, {
        cause: error
      });
    }

    return resolveRefs(root, byID);
  });

  eleventyConfig.addGlobalData("entities", () => {
    const loadedSourceFiles = loadJsonFiles("./data/sources");
    const loadedEntityFiles = loadJsonFiles("./data/entities");

    // References can point to sources or entities.
    const byID = buildByID([
      ...loadedSourceFiles,
      ...loadedEntityFiles
    ]);

    // Only entities are exposed in these groups.
    const entityByID = buildByID(loadedEntityFiles);

    const radioProfiles=JSON.parse(fs.readFileSync("public/records/openmhz/officer-associations.json","utf8")).profiles;
    const callSignProfiles=JSON.parse(fs.readFileSync("data/officer-call-sign-assignments.json","utf8")).profiles;
    const all = Object.create(null);
    const byType = Object.create(null);
    byType["police-radio-excerpt-page"] = [];

    for (const [id, entity] of Object.entries(entityByID)) {
      const resolvedEntity = withProfileRadioIdentifiers(resolveRefs(entity, byID),radioProfiles,callSignProfiles);
      validateProfileTabs(resolvedEntity);

      all[id] = resolvedEntity;

      const type = resolvedEntity.type;

      // Keep disabled excerpt pages addressable in entities.all, but exclude
      // them from pagination and the index. Cleanup removes their old HTML.
      if (type === "police-radio-excerpt-page") {
        if (resolvedEntity.enabled !== undefined && typeof resolvedEntity.enabled !== "boolean") {
          throw new Error(`Excerpt page ${id}: enabled must be a boolean`);
        }
        if (resolvedEntity.enabled === false) continue;
      }

      if (typeof type === "string" && type.length > 0) {
        if (!byType[type]) {
          byType[type] = [];
        }

        byType[type].push(resolvedEntity);
      }
    }

    return { all, byType };
  });

  eleventyConfig.addWatchTarget("./root.json");
  eleventyConfig.addWatchTarget("./data/sources");
  eleventyConfig.addWatchTarget("./data/entities");
  eleventyConfig.addWatchTarget("./public/records/**/*.csv");

  return {
    dir: {
      input: "src",
      output: "public"
    },
    templateFormats: ["njk"],
    htmlTemplateEngine: "njk"
  };
}

