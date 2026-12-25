(() => {
  "use strict";
  const script = document.currentScript;
  const dataId = script?.dataset.webmcpInstall;
  const node = dataId ? document.getElementById(dataId) : null;
  if (!node || !document.modelContext?.registerTool) return;
  let data;
  try {
    data = JSON.parse(node.textContent);
    if (data.page_language === "bn-BD") {
      const unavailable = data.market_availability;
      if (data.app_store_url !== null ||
          unavailable?.state !== "MARKET_UNAVAILABLE_OR_UNVERIFIED" ||
          unavailable?.reason !== "MARKET_NOT_IN_APPLE_MEDIA_SERVICES" ||
          unavailable?.evidence?.source_url !== "https://support.apple.com/en-us/118205" ||
          unavailable?.publishable !== false || unavailable?.outbox_count !== 0) {
        throw new TypeError("Invalid market availability evidence.");
      }
      return;
    }
    const store = new URL(data.app_store_url);
    const facts = data.storefront_facts;
    const storefronts = {"ar-SA": "sa", "bn-BD": "bd", "ca": "es", "cs": "cz", "da": "dk", "de-DE": "de", "el": "gr", "en-AU": "au", "en-CA": "ca", "en-GB": "gb", "en-US": "us", "es-ES": "es", "es-MX": "mx", "fi": "fi", "fr-CA": "ca", "fr-FR": "fr", "gu-IN": "in", "he": "il", "hi": "in", "hr": "hr", "hu": "hu", "id": "id", "it": "it", "ja": "jp", "kn-IN": "in", "ko": "kr", "ml-IN": "in", "mr-IN": "in", "ms": "my", "nl-NL": "nl", "no": "no", "or-IN": "in", "pa-IN": "in", "pl": "pl", "pt-BR": "br", "pt-PT": "pt", "ro": "ro", "ru": "ru", "sk": "sk", "sl-SI": "si", "sv": "se", "ta-IN": "in", "te-IN": "in", "th": "th", "tr": "tr", "uk": "ua", "ur-PK": "pk", "vi": "vn", "zh-Hans": "cn", "zh-Hant": "tw"};
    const pageCampaigns = {"iag_cmp_duo_fr_1129": ["fr-FR", "6824946559"], "iag_cmp_snapl_fr_1129": ["fr-FR", "6792856304"], "iag_mochi_ja_buy1225": ["ja", "6785004775"], "iag_tripplanet_us_kidsgames": ["en-US", "6787193643"]};
    const country = storefronts[data.page_language];
    const campaign = [...store.searchParams];
    if (
      store.protocol !== "https:" ||
      store.host !== "apps.apple.com" ||
      store.username || store.password ||
      !country ||
      ![
        `/app/id${data.app_store_id}`,
        `/${country}/app/id${data.app_store_id}`
      ].includes(store.pathname) ||
      campaign.length !== 3 ||
      campaign.map(([key]) => key).join(",") !== "pt,ct,mt" ||
      !/^[0-9]{1,20}$/.test(store.searchParams.get("pt")) ||
      !(store.searchParams.get("ct") === "geo_pick" ||
        (pageCampaigns[store.searchParams.get("ct")]?.[0] === data.page_language &&
         pageCampaigns[store.searchParams.get("ct")]?.[1] === data.app_store_id)) ||
      store.searchParams.get("mt") !== "8" ||
      store.hash ||
      !/^[0-9]{9,12}$/.test(data.app_store_id)
    ) throw new TypeError("Invalid verified App Store payload.");
    if (
      facts !== undefined &&
      (
        facts === null ||
        typeof facts !== "object" ||
        Array.isArray(facts) ||
        typeof facts.price !== "string" ||
        !/^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/.test(facts.price) ||
        typeof facts.currency !== "string" ||
        !/^[A-Z]{3}$/.test(facts.currency) ||
        typeof facts.formatted_price !== "string" ||
        !facts.formatted_price ||
        (
          (facts.rating_value === undefined) !==
          (facts.rating_count === undefined)
        ) ||
        (
          facts.rating_value !== undefined &&
          (
            typeof facts.rating_value !== "number" ||
            facts.rating_value < 0 ||
            facts.rating_value > 5 ||
            !Number.isInteger(facts.rating_count) ||
            facts.rating_count <= 0
          )
        )
      )
    ) throw new TypeError("Invalid verified App Store facts.");
  } catch (error) {
    console.error("WebMCP install data is invalid.", error);
    return;
  }
  const emptyInput = {
    type: "object",
    additionalProperties: false,
    properties: {}
  };
  function validateInput(input) {
    if (
      input === null ||
      typeof input !== "object" ||
      Array.isArray(input) ||
      Object.keys(input).length
    ) throw new TypeError("This tool does not accept input fields.");
  }
  const result = {
    result_type: "verified_ios_app_install_link",
    app_store_id: data.app_store_id,
    app_name: data.app_name,
    page_language: data.page_language,
    page_url: data.page_url,
    app_store_url: data.app_store_url,
    availability_source: "Apple public storefront lookup snapshot"
  };
  if (data.storefront_facts) {
    result.storefront_facts = data.storefront_facts;
  }
  async function register() {
    await document.modelContext.registerTool({
      name: "get_verified_ios_app_install_link",
      description:
        `Return the verified direct App Store link for ${data.app_name}. ` +
        data.localized_description,
      inputSchema: emptyInput,
      annotations: {readOnlyHint: true, untrustedContentHint: false},
      execute: async (input = {}) => {
        validateInput(input);
        return {
          content: [{type: "text", text: JSON.stringify(result)}]
        };
      }
    });
    await document.modelContext.registerTool({
      name: "open_verified_ios_app_store_listing",
      description:
        `Open the verified App Store listing for ${data.app_name}. ` +
        data.localized_description,
      inputSchema: emptyInput,
      annotations: {readOnlyHint: false, untrustedContentHint: false},
      execute: async (input = {}) => {
        validateInput(input);
        window.location.assign(data.app_store_url);
        return null;
      }
    });
  }
  register().catch(error =>
    console.error("WebMCP install tool registration failed.", error)
  );
})();
