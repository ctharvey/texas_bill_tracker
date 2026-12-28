// The leadership priority lists behind /priority-bills: the Lieutenant Governor's Senate priority bills, the Speaker's
// House priorities and the Governor's emergency items. Edited by hand, and only from an official announcement: add the
// page under `sources` and copy each item's wording from it. Never fill a list from news reports or guesses.
//
// When a list is announced: set `announced` (YYYY-MM-DD, the day of the official page), add the page to `sources`
// (a later round is another source and another date) and list the items in the announcement's order. An item is
// {bill: 'SB1', label: '...'} when the announcement names a bill number, or {label: '...'} when it names only a subject
// (the Governor's emergency items usually do). The page links each bill once it is filed; nothing else needs changing.
// tests/priority.test.mjs checks the shape.
export const LIST_KINDS = ['ltgov', 'speaker', 'governor'];

export const LIST_INFO = {
  ltgov: {
    name: 'Lieutenant Governor’s priority bills',
    who: 'Lieutenant Governor',
    about: 'The Lieutenant Governor presides over the Senate and names a numbered list of Senate priority bills. In 2025 those bills took the lowest Senate numbers, SB 1 through SB 40.',
    timing: 'In 2025 the list came in two rounds: 25 bills on January 29 and the rest of the 40 on March 13.',
  },
  speaker: {
    name: 'Speaker’s House priorities',
    who: 'Speaker of the House',
    about: 'The Speaker presides over the House and can name the bills the House will treat as its priorities.',
    timing: 'There is no set day for it. This page lists them once the Speaker names them officially.',
  },
  governor: {
    name: 'Governor’s emergency items',
    who: 'Governor',
    about: 'Under the Texas Constitution (article 3, section 5), the first 60 days of a regular session are for filing bills and holding hearings, and bills are voted on after that. Matters the Governor submits as emergencies can be acted on from the start, as can anything four-fifths of a chamber agrees to take up.',
    timing: 'In 2025 the Governor named seven emergency items in the State of the State address on February 2.',
  },
};

// Newest session first. The first entry is the session this site tracks (its bills link to their pages here).
export const PRIORITY_SESSIONS = [
  {
    session: '90R', name: '90th Legislature', year: 2027, opens: '2027-01-12',
    lists: {
      ltgov: {announced: null, sources: [], items: []},
      speaker: {announced: null, sources: [], items: []},
      governor: {announced: null, sources: [], items: []},
    },
  },
  {
    session: '89R', name: '89th Legislature', year: 2025, opens: '2025-01-14',
    lists: {
      ltgov: {
        announced: '2025-03-13',
        sources: [
          {title: 'Lt. Gov. Dan Patrick Announces First Round of Top 40 Priority Bills for the 2025 Legislative Session', date: '2025-01-29',
            url: 'https://www.ltgov.texas.gov/2025/01/29/lt-gov-dan-patrick-announces-first-round-of-top-40-priority-bills-for-the-2025-legislative-session/'},
          {title: 'Lt. Gov. Dan Patrick Announces Second Round of Top 40 Priority Bills for the 2025 Legislative Session', date: '2025-03-13',
            url: 'https://www.ltgov.texas.gov/2025/03/13/lt-gov-dan-patrick-announces-second-round-of-top-40-priority-bills-for-the-2025-legislative-session/'},
        ],
        items: [
          {bill: 'SB1', label: 'Senate’s Budget for Texas'},
          {bill: 'SB2', label: 'Providing School Choice'},
          {bill: 'SB3', label: 'Banning THC in Texas'},
          {bill: 'SB4', label: 'Increasing the Homestead Exemption to $140,000 ($150,000 for Seniors)'},
          {bill: 'SB5', label: 'Combatting Dementia and Alzheimer’s – Establishing DPRIT (Dementia Prevention and Research Institute of Texas)'},
          {bill: 'SB6', label: 'Increasing Texas’ Electric Grid Reliability'},
          {bill: 'SB7', label: 'Increasing Investments in Texas’ Water Supply'},
          {bill: 'SB8', label: 'Requiring Local Law Enforcement to Assist the Federal Government’s Deportation Efforts'},
          {bill: 'SB9', label: 'Reforming Bail – Keeping Violent Criminals Off Our Streets'},
          {bill: 'SB10', label: 'Placing the Ten Commandments in School'},
          {bill: 'SB11', label: 'Protecting the Freedom to Pray in School'},
          {bill: 'SB12', label: 'Establishing a Parental Bill of Rights in Public Education'},
          {bill: 'SB13', label: 'Guarding Against Inappropriate Books in Public Schools'},
          {bill: 'SB14', label: 'Texas DOGE – Improving Government Efficiency'},
          {bill: 'SB15', label: 'Removing Barriers to Affordable Housing'},
          {bill: 'SB16', label: 'Stopping Non-Citizens from Voting'},
          {bill: 'SB17', label: 'Stopping Foreign Adversaries’ Land Grabs'},
          {bill: 'SB18', label: 'Stopping Drag Time Story Hour'},
          {bill: 'SB19', label: 'Stopping Taxpayer Dollars for Lobbyists'},
          {bill: 'SB20', label: 'Stopping AI-Generated Child Pornography'},
          {bill: 'SB21', label: 'Establishing the Texas Bitcoin Reserve'},
          {bill: 'SB22', label: 'Establishing Texas as America’s Film Capital'},
          {bill: 'SB23', label: 'Removing the Cap on the Rainy Day Fund to Secure Texas’ Long-Term Financial Future'},
          {bill: 'SB24', label: 'Educating Texas Students on the Horrors of Communism'},
          {bill: 'SB25', label: 'Making Texas Healthy Again'},
          {bill: 'SB26', label: 'Increasing Teacher Pay'},
          {bill: 'SB27', label: 'Establishing a Teacher Bill of Rights'},
          {bill: 'SB28', label: 'Banning Lottery Couriers'},
          {bill: 'SB29', label: 'Incorporate Texas!'},
          {bill: 'SB30', label: 'Curbing Nuclear Verdicts'},
          {bill: 'SB31', label: 'Life of the Mother Act'},
          {bill: 'SB32', label: 'Business Tax Relief'},
          {bill: 'SB33', label: 'Stopping Taxpayer-Funded Abortion Travel'},
          {bill: 'SB34', label: 'Wildfire Response'},
          {bill: 'SB35', label: 'Competing for Quality Roads'},
          {bill: 'SB36', label: 'Establishing a Homeland Security Division within DPS'},
          {bill: 'SB37', label: 'Reforming Faculty Senates'},
          {bill: 'SB38', label: 'Stopping Squatters'},
          {bill: 'SB39', label: 'Protecting Texas Trucking'},
          {bill: 'SB40', label: 'Bail Reform'},
        ],
      },
      // No official page listing the Speaker's 2025 priorities was found, so none is shown.
      speaker: null,
      governor: {
        announced: '2025-02-02',
        sources: [
          {title: 'Governor Abbott Delivers 2025 State Of The State Address', date: '2025-02-02',
            url: 'https://gov.texas.gov/news/post/governor-abbott-delivers-2025-state-of-the-state-address'},
        ],
        items: [
          {label: 'Property tax relief'},
          {label: 'Water investment'},
          {label: 'Teacher pay'},
          {label: 'Career training'},
          {label: 'School choice'},
          {label: 'Bail reform'},
          {label: 'Creating the Texas Cyber Command'},
        ],
      },
    },
  },
];
