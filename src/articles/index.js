// The site's articles, newest first: short, plain-language pieces on bills, each linked from the pages of the bills it
// covers and of the members who filed or carry them. To add one, write src/articles/<slug>.md (the body, in the small
// Markdown subset features/articles/model.js renders) and add its entry here. tests/articles.test.mjs checks both.
//   slug     the address, /articles/<slug>: lower case letters, digits and hyphens. Published, so never change it.
//   title    the headline, also the page title.
//   date     the day it was published, YYYY-MM-DD.
//   summary  one or two sentences, for lists and the page description.
//   bills    the bills it covers (IDs as in bills.json, "HB1285"). Each bill's page links to the article, and so does
//            the page of every member who authors, coauthors, sponsors or cosponsors one of them.
//   members  optional: member codes ("A4965") of anyone else the article is about, linked from their pages too.
//   tags     topic words for readers and for social posts.
//   ai       optional: articles are marked as written by AI unless this is false. Set false only when a person wrote it.
export const ARTICLES = [
  {
    slug: 'hb1285-flood-disclosures-home-sales',
    title: 'HB 1285 would have Texas home sellers disclose more about flooding',
    date: '2026-12-11',
    summary: 'A bill filed for the 2027 session would add flood and water-damage questions to the disclosure form most Texas home sellers give buyers.',
    bills: ['HB1285'],
    members: [],
    tags: ['Flooding', 'Real estate', 'Flood insurance', 'Home buying'],
  },
];
