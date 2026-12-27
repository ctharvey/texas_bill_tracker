// The site's issue guides (/guide/<slug>): every bill on one subject, grouped by what it would do, with one neutral line
// each. Edited by hand. Read the bill's own text before writing its line, say what it "would" do and nothing about
// whether that is good, and name no organization. tests/guides.test.mjs checks the shape.
//   slug      the address, /guide/<slug>: lower case letters, digits and hyphens. Published, so never change it.
//   title     the headline, also the page title.
//   summary   one or two sentences, for the page description.
//   subject   the official subject heading that decides which bills belong, without its code ("Data Centers").
//   topic     the slug of the matching /topic page.
//   reviewed  the day the lines were last checked against the bill texts, YYYY-MM-DD.
//   groups    {title, about, entries}. An entry is {bills, says}; bills with the same text share one entry. A bill is
//             listed once in a guide.
//   excluded  bills that carry the subject but are left off on purpose: {bill, reason}. The build reports any other bill
//             that carries the subject and is not listed; it never adds one to the page.
//   ai        optional: guides are marked as written by AI unless this is false. Set false only when a person wrote it.
export const GUIDES = [
  {
    slug: 'data-centers',
    title: 'Texas data center bills in the 2027 session',
    summary: 'Every data center bill filed for the 2027 Texas session, grouped by what it would do: sales tax exemptions, local incentives, permits, public disclosure, water and electricity costs.',
    subject: 'Data Centers',
    topic: 'data-centers',
    reviewed: '2026-12-26',
    groups: [
      {
        title: 'State sales tax exemptions',
        about: 'Texas exempts certain purchases for data centers certified by the comptroller from sales tax, under Tax Code sections 151.359 and 151.3595. These bills would repeal both sections. They differ in what happens to exemptions already granted.',
        entries: [
          {bills: ['HB167', 'HB408', 'HB681', 'HB1271'], says: 'Would repeal the exemptions. Data centers certified before the law takes effect would keep theirs until its set period ends, and pending applications would be denied. The four bills have the same text.'},
          {bills: ['SB293', 'HB1139'], says: 'Would repeal the exemptions and end the ones already granted on the day the law takes effect. Pending applications would be denied. The two bills have the same text.'},
          {bills: ['HB750'], says: 'Would repeal the exemptions. The bill does not say what happens to data centers that are already certified.'},
          {bills: ['HB851'], says: 'Would repeal the exemptions and make data centers ineligible for state enterprise zone benefits, including enterprise project tax refunds. The bill does not say what happens to exemptions already granted.'},
        ],
      },
      {
        title: 'Local incentives and agreements',
        about: 'Cities and counties can offer property tax abatements, grants and other development agreements. These bills would limit or bar them for data centers.',
        entries: [
          {bills: ['HB732'], says: 'Would bar property tax abatements, city and county development payments and tax increment money that benefit a data center, and make data centers ineligible for Texas Enterprise Fund grants and the state’s school property tax incentive program.'},
          {bills: ['SB36'], says: 'Would bar property tax abatements and city or county development agreements for data centers registered for the state sales tax exemption, and deny that exemption to a data center that has one of those agreements.'},
          {bills: ['HB1225'], says: 'Would cap a city’s property tax abatement for a data center at 50 percent of the value that could otherwise be abated in any year.'},
          {bills: ['HB706'], says: 'Would require at least five public hearings and voter approval before a city could make an economic development agreement for a data center of 100,000 square feet or more.'},
        ],
      },
      {
        title: 'Permits, siting and local approval',
        about: 'These bills would add a permit, a local vote, a notice or a county rule before a data center could be built or expanded.',
        entries: [
          {bills: ['SB296', 'HB1273'], says: 'Would pause construction and expansion of larger data centers for two years, then require voter approval in a local election and a state permit. Permitted data centers would make yearly payments to county residents. The bills would also repeal the sales tax exemptions and end the ones already granted. The two bills have the same text.'},
          {bills: ['HB928'], says: 'Would require a vote of approval at a public hearing before a data center could be built: by the city’s governing body inside a city, or by the commissioners court in an unincorporated area.'},
          {bills: ['HB587'], says: 'Would require a county permit, after at least two public hearings, to build certain industrial facilities in an unincorporated area. Data centers are one of several kinds the bill names, along with power plants, factories and landfills.'},
          {bills: ['SB34'], says: 'Would let counties create zoning districts for large computing facilities in unincorporated areas, with rules on location, noise, water and roads, and require a special use permit there.'},
          {bills: ['HB547'], says: 'Would let counties require noise studies and a site approval, with maximum sound levels, for facilities of certain large electricity customers in unincorporated areas.'},
          {bills: ['SB32'], says: 'Would require a Public Utility Commission permit before construction of a computing site expected to need at least 75 megawatts. The commission would weigh water, energy, environmental and grid effects. Information in the application would be confidential.'},
          {bills: ['HB1489'], says: 'Would require a Texas Commission on Environmental Quality permit to build a data center expected to need at least 75 megawatts, with a water efficiency plan and water-efficient cooling.'},
          {bills: ['HB1255'], says: 'Would require developers of data centers of 250,000 square feet or more to register with the Public Utility Commission, notify property owners and residents within three miles, and hold a community meeting before construction.'},
          {bills: ['HB1252'], says: 'Would require anyone applying for a Texas Commission on Environmental Quality permit to operate a data center to notify the county commissioners court at least a week before applying.'},
        ],
      },
      {
        title: 'Public disclosure',
        about: 'These bills are about what governments must make public about data center projects.',
        entries: [
          {bills: ['HB696'], says: 'Would bar government bodies from signing agreements with private entities that keep information about a data center project from the public.'},
          {bills: ['HB374'], says: 'Would allow such nondisclosure agreements only for up to two years and only after public notice and a vote at a public meeting. The rule covers data centers expected to need at least 25 megawatts.'},
          {bills: ['HB734', 'HB1272'], says: 'Would require local governments to give the state complete copies of their data center incentive agreements for public disclosure, with limited redactions, and hold back payments until they do. The two bills have the same text.'},
        ],
      },
      {
        title: 'Water and cooling',
        about: 'These bills are about how much water data centers use, how they are cooled and who is told.',
        entries: [
          {bills: ['SB338'], says: 'Would require large data centers connecting to the ERCOT grid to use certain water-saving cooling systems and report their water use each year. It would also set conditions on tax agreements and local grants or loans for data centers, and cap city property tax abatements at 50 percent.'},
          {bills: ['HB529'], says: 'Would require data centers above certain electricity or water thresholds to register with the state, assess their effect on water resources, file a conservation plan and report water use each year, with public hearings. It would not limit how much water they may use.'},
          {bills: ['SB35'], says: 'Would require ERCOT, the state’s main grid operator, to share information about large electricity customers with the Texas Water Development Board for water planning. The shared information would be confidential.'},
        ],
      },
      {
        title: 'Electricity costs',
        about: 'This bill is about who pays for the transmission lines that serve computing sites.',
        entries: [
          {bills: ['SB33'], says: 'Would put data centers and other large computing sites in their own rate class for transmission costs, so that costs attributable to them are not paid by other customers.'},
        ],
      },
    ],
    excluded: [],
  },
];
