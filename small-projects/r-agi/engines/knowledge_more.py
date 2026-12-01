"""Second curated knowledge pack: 69 additional topics.

The builder receives the main knowledge module's entry factory so this file can
stay data-oriented without importing the partially initialised knowledge module
at runtime.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engines.knowledge import KnowledgeEntry


def build_entries(entry: Callable[..., "KnowledgeEntry"]) -> tuple["KnowledgeEntry", ...]:
    return (
        # -- Space ---------------------------------------------------------
        entry(
            "sun",
            "The Sun",
            "The Sun is the star at the centre of our solar system, a ball of "
            "hydrogen and helium about 4.6 billion years old. Nuclear fusion in its "
            "core releases energy that reaches Earth after roughly eight minutes and "
            "twenty seconds. Its gravity holds the planets in orbit.",
            "sol",
            "solar",
            "solar energy",
            tags=("space", "science"),
        ),
        entry(
            "mars",
            "Mars",
            "Mars is the fourth planet from the Sun and the second-smallest planet in "
            "the solar system. Its red colour comes from iron oxide dust, its atmosphere "
            "is thin carbon dioxide, and it hosts Olympus Mons, the tallest known "
            "volcano. It has two small moons, Phobos and Deimos.",
            "red planet",
            "martian",
            tags=("space", "science"),
        ),
        entry(
            "jupiter",
            "Jupiter",
            "Jupiter is the largest planet in the solar system, a gas giant with a mass "
            "more than twice that of all the other planets combined. Its Great Red Spot "
            "is a long-lived storm larger than Earth, and it has dozens of moons, "
            "including the four large Galilean moons.",
            "gas giant",
            "great red spot",
            "galilean moons",
            tags=("space", "science"),
        ),
        entry(
            "saturn",
            "Saturn",
            "Saturn is the sixth planet from the Sun and is famous for its bright ring "
            "system, made mostly of ice and rock. It is the least dense planet, less "
            "dense than water, and its moon Titan has a thick atmosphere and lakes of "
            "liquid methane.",
            "rings",
            "titan",
            "enceladus",
            tags=("space", "science"),
        ),
        entry(
            "galaxy",
            "Galaxies",
            "A galaxy is a gravitationally bound system of stars, gas, dust and dark "
            "matter. The Milky Way is a barred spiral galaxy containing hundreds of "
            "billions of stars; the observable universe contains billions of galaxies, "
            "often grouped into clusters and superclusters.",
            "milky way",
            "spiral galaxy",
            "andromeda",
            tags=("space", "science"),
        ),
        entry(
            "star",
            "Stars",
            "A star is a massive sphere of plasma held together by gravity and powered "
            "by nuclear fusion, mainly converting hydrogen into helium. Its mass "
            "determines its temperature, colour and lifespan: heavy stars burn brighter "
            "and die younger, sometimes as supernovae.",
            "stellar",
            "nuclear fusion",
            "supernova",
            tags=("space", "science"),
        ),
        entry(
            "telescope",
            "Telescopes",
            "A telescope collects light or other radiation to make distant objects "
            "brighter and clearer. Refracting telescopes use lenses, reflecting "
            "telescopes use mirrors, and radio telescopes detect long-wavelength "
            "radiation. Hubble and the James Webb Space Telescope observe from above "
            "most of Earth's atmosphere.",
            "hubble",
            "james webb",
            "jwst",
            "observatory",
            tags=("space", "science", "technology"),
        ),
        # -- Earth and environment ----------------------------------------
        entry(
            "water",
            "Water",
            "Water is a molecule of two hydrogen atoms bonded to one oxygen atom. Its "
            "polarity and hydrogen bonds make it an excellent solvent, give it a high "
            "heat capacity, and make ice less dense than liquid water. It covers about "
            "71% of Earth's surface and is essential to life.",
            "h2o",
            "liquid water",
            "solvent",
            tags=("science", "earth"),
        ),
        entry(
            "oxygen",
            "Oxygen",
            "Oxygen is element 8 and a gas that makes up about 21% of Earth's "
            "atmosphere. It is essential for aerobic respiration and combustion, and "
            "ozone, a form of oxygen, shields the surface from much ultraviolet "
            "radiation. Most atmospheric oxygen comes from photosynthesis.",
            "o2",
            "ozone",
            tags=("science", "chemistry", "earth"),
        ),
        entry(
            "carbon",
            "Carbon",
            "Carbon is element 6 and the backbone of organic chemistry because it forms "
            "four strong covalent bonds and can create long chains and rings. Diamond "
            "and graphite are pure carbon arranged differently. The carbon cycle moves "
            "carbon between the atmosphere, oceans, soil and living things.",
            "carbon cycle",
            "organic chemistry",
            "diamond",
            "graphite",
            tags=("science", "chemistry"),
        ),
        entry(
            "rock-cycle",
            "The rock cycle",
            "The rock cycle describes how igneous, sedimentary and metamorphic rocks "
            "transform over time through melting, cooling, weathering, erosion, "
            "compaction and heat and pressure. Plate tectonics drives much of the "
            "process, and the cycle has no single starting point.",
            "igneous",
            "sedimentary",
            "metamorphic",
            "rocks",
            tags=("science", "earth", "geology"),
        ),
        entry(
            "rainforest",
            "Rainforests",
            "Rainforests are dense forests with high rainfall and layered canopies, "
            "found near the equator in the Amazon, Congo and Southeast Asia. They hold "
            "a large share of terrestrial biodiversity, influence rainfall and store "
            "carbon. Deforestation threatens species and releases stored carbon.",
            "tropical rainforest",
            "jungle",
            "canopy",
            tags=("science", "earth", "environment"),
        ),
        entry(
            "himalayas",
            "The Himalayas",
            "The Himalayas are a mountain range formed by the collision of the Indian "
            "and Eurasian plates. They contain Mount Everest and many of the world's "
            "highest peaks, influence the Asian monsoon, and feed major rivers "
            "including the Ganges and Brahmaputra.",
            "himalaya",
            "himalayan",
            "mountains",
            tags=("geography", "earth"),
        ),
        entry(
            "arctic",
            "The Arctic",
            "The Arctic is the polar region around the North Pole, made up largely of "
            "the Arctic Ocean surrounded by land. It has sea ice, permafrost, tundra "
            "and Indigenous communities, and it is warming faster than the global "
            "average. It is not the same as Antarctica, which is a continent.",
            "north pole",
            "sea ice",
            "tundra",
            "permafrost",
            tags=("geography", "earth", "environment"),
        ),
        # -- Life science --------------------------------------------------
        entry(
            "plant",
            "Plants",
            "Plants are multicellular organisms that usually use photosynthesis to make "
            "food from sunlight, carbon dioxide and water. They have cell walls made of "
            "cellulose, and most have roots, stems and leaves. They release oxygen and "
            "form the base of most land food webs.",
            "plants",
            "flora",
            "botany",
            tags=("science", "biology"),
        ),
        entry(
            "animal",
            "Animals",
            "Animals are multicellular organisms that obtain energy by eating other "
            "organisms rather than photosynthesising. Most can move at some stage, and "
            "most have specialised tissues, muscles and nervous systems. They range "
            "from sponges and insects to fish, birds and mammals.",
            "animals",
            "fauna",
            "zoology",
            tags=("science", "biology"),
        ),
        entry(
            "mammal",
            "Mammals",
            "Mammals are warm-blooded vertebrates with hair or fur and mammary glands "
            "that produce milk for their young. They have three middle-ear bones and "
            "most give birth to live young. Monotremes lay eggs, marsupials raise "
            "underdeveloped young in pouches, and placental mammals include humans.",
            "mammals",
            "mammalia",
            tags=("science", "biology"),
        ),
        entry(
            "bird",
            "Birds",
            "Birds are feathered, egg-laying vertebrates descended from dinosaurs. They "
            "have beaks, wings, lightweight skeletons and high metabolic rates, and "
            "most can fly. Around 11,000 species live in habitats from polar seas to "
            "tropical forests.",
            "birds",
            "avian",
            "ornithology",
            tags=("science", "biology"),
        ),
        entry(
            "insect",
            "Insects",
            "Insects are invertebrates with a hard exoskeleton, three body sections and "
            "six legs. They are the most diverse group of animals, with over a million "
            "described species, and many undergo metamorphosis. Bees, ants and "
            "butterflies are insects; spiders and ticks are not.",
            "insects",
            "bugs",
            "entomology",
            tags=("science", "biology"),
        ),
        entry(
            "fungi",
            "Fungi",
            "Fungi are a kingdom of organisms that absorb nutrients from their "
            "surroundings rather than photosynthesise. Their cell walls contain chitin, "
            "and their bodies form thread-like hyphae called mycelium. Mushrooms, "
            "moulds and yeasts are fungi, and many recycle dead material.",
            "fungus",
            "mushroom",
            "yeast",
            "mycelium",
            tags=("science", "biology"),
        ),
        entry(
            "bacteria",
            "Bacteria",
            "Bacteria are single-celled prokaryotes without a nucleus or membrane-bound "
            "organelles. They are everywhere, including in the human microbiome, and "
            "only a small fraction cause disease. Antibiotics target bacteria, not "
            "viruses, and overuse contributes to resistance.",
            "bacterium",
            "microbes",
            "microbiome",
            tags=("science", "biology", "health"),
        ),
        entry(
            "ecology",
            "Ecology",
            "Ecology studies how organisms interact with each other and their "
            "environment. It examines populations, communities and ecosystems, "
            "including energy flow, food webs, nutrient cycles and biodiversity. "
            "Ecosystems can be studied at scales from a puddle to the whole planet.",
            "ecosystem",
            "ecosystems",
            "food web",
            "biodiversity",
            tags=("science", "biology", "environment"),
        ),
        # -- Chemistry -----------------------------------------------------
        entry(
            "molecule",
            "Molecules",
            "A molecule is a group of atoms held together by covalent bonds, such as "
            "water, oxygen or glucose. Its formula shows which atoms are present, while "
            "its shape affects properties and reactions. Ionic compounds such as table "
            "salt form lattices rather than discrete molecules.",
            "molecules",
            "covalent bond",
            "chemical formula",
            tags=("science", "chemistry"),
        ),
        entry(
            "acid-base",
            "Acids and bases",
            "Acids donate protons and bases accept them in the Brønsted-Lowry model; "
            "the Lewis model broadens this to electron-pair acceptors and donors. The "
            "pH scale measures hydrogen-ion concentration, usually from 0 to 14. Acids "
            "and bases neutralise each other to form water and a salt.",
            "acid",
            "base",
            "ph",
            "neutralisation",
            tags=("science", "chemistry"),
        ),
        entry(
            "chemical-reaction",
            "Chemical reactions",
            "A chemical reaction rearranges atoms by breaking and forming bonds, "
            "producing new substances. Mass is conserved, and reactions absorb or "
            "release energy. Catalysts speed reactions without being consumed; "
            "combustion, rusting and photosynthesis are examples.",
            "chemical reactions",
            "reaction",
            "catalyst",
            "combustion",
            tags=("science", "chemistry"),
        ),
        entry(
            "hydrogen",
            "Hydrogen",
            "Hydrogen is element 1, the lightest and most abundant element in the "
            "universe. It powers stars through fusion and can be used in fuel cells, "
            "but most industrial hydrogen is currently made from fossil fuels. It is "
            "a colourless, highly flammable gas at room temperature.",
            "h2",
            "fuel cell",
            "element 1",
            tags=("science", "chemistry"),
        ),
        entry(
            "carbon-dioxide",
            "Carbon dioxide",
            "Carbon dioxide (CO2) is a colourless gas made of one carbon and two oxygen "
            "atoms. It is released by respiration and combustion, absorbed by "
            "photosynthesis, and is a greenhouse gas. Its concentration in the "
            "atmosphere has risen sharply since industrialisation.",
            "co2",
            "greenhouse gas",
            "carbon",
            tags=("science", "chemistry", "environment"),
        ),
        # -- History -------------------------------------------------------
        entry(
            "mesopotamia",
            "Mesopotamia",
            "Mesopotamia was an ancient region between the Tigris and Euphrates rivers, "
            "in modern Iraq and neighbouring areas. Sumerian city-states developed "
            "cuneiform writing, irrigation and early law codes there. It is often "
            "called the Fertile Crescent, though farming arose in several regions.",
            "sumer",
            "cuneiform",
            "fertile crescent",
            "babylon",
            tags=("history", "ancient"),
        ),
        entry(
            "ancient-china",
            "Ancient China",
            "Ancient China developed along the Yellow and Yangtze rivers and was ruled "
            "by a succession of dynasties. It produced paper, printing, gunpowder and "
            "the magnetic compass, and ideas such as the Mandate of Heaven. The "
            "Qin dynasty unified much of China in the third century BCE.",
            "china",
            "chinese dynasties",
            "qin",
            "mandate of heaven",
            tags=("history", "ancient"),
        ),
        entry(
            "ottoman-empire",
            "The Ottoman Empire",
            "The Ottoman Empire began around 1299 in Anatolia and grew to control parts "
            "of the Balkans, the Middle East and North Africa. It captured "
            "Constantinople in 1453 and was dissolved after the First World War, "
            "leading to the modern Turkish republic.",
            "ottoman",
            "constantinople",
            "istanbul",
            tags=("history",),
        ),
        entry(
            "american-revolution",
            "The American Revolution",
            "The American Revolution was a political and military conflict in which "
            "the Thirteen Colonies broke from Britain. Tensions over taxation and "
            "representation led to war in 1775 and the Declaration of Independence in "
            "1776; the Treaty of Paris recognised independence in 1783.",
            "revolutionary war",
            "1776",
            "declaration of independence",
            tags=("history", "civics"),
        ),
        entry(
            "american-civil-war",
            "The American Civil War",
            "The American Civil War (1861–1865) was fought between the Union and the "
            "Confederacy after several slave states seceded. Slavery's expansion, "
            "states' rights and economic differences were central issues. The Union "
            "prevailed, slavery was abolished, and Reconstruction followed.",
            "civil war",
            "union",
            "confederacy",
            "abraham lincoln",
            tags=("history", "civics"),
        ),
        entry(
            "civil-rights-movement",
            "The civil rights movement",
            "The US civil rights movement of the 1950s and 1960s challenged racial "
            "segregation and disenfranchisement. Brown v. Board of Education, the "
            "Montgomery bus boycott, sit-ins and marches led by figures such as Martin "
            "Luther King Jr. helped produce the Civil Rights Act of 1964 and the Voting "
            "Rights Act of 1965.",
            "civil rights",
            "martin luther king",
            "mlk",
            "segregation",
            tags=("history", "civics"),
        ),
        entry(
            "holocaust",
            "The Holocaust",
            "The Holocaust was the Nazi genocide of European Jews during the Second "
            "World War. Nazi Germany and its collaborators murdered about six million "
            "Jews, along with Roma, disabled people, political prisoners and others, "
            "through ghettos, mass shootings and death camps such as Auschwitz.",
            "shoah",
            "auschwitz",
            "genocide",
            tags=("history",),
        ),
        entry(
            "space-race",
            "The Space Race",
            "The Space Race was a Cold War competition in space exploration between the "
            "United States and the Soviet Union. Sputnik in 1957 and Yuri Gagarin's "
            "flight in 1961 led to Apollo 11 landing astronauts on the Moon in 1969. "
            "It accelerated rocket, satellite and computing technology.",
            "sputnik",
            "apollo program",
            "gagarin",
            tags=("history", "space"),
        ),
        # -- Civics and economics -----------------------------------------
        entry(
            "democracy",
            "Democracy",
            "Democracy is a system in which political power is derived from the people, "
            "usually through free and fair elections. It also depends on the rule of "
            "law, protected rights, an independent judiciary and peaceful transfers of "
            "power. Democracies can be direct or representative, and not every "
            "election makes a system democratic.",
            "democratic",
            "elections",
            "representative democracy",
            tags=("civics", "politics"),
        ),
        entry(
            "capitalism",
            "Capitalism",
            "Capitalism is an economic system based mainly on private ownership, "
            "markets and profit-seeking, with prices shaped by supply and demand. Real "
            "economies are mixed, combining markets with regulation, public services "
            "and redistribution. It has produced growth and innovation alongside "
            "inequality and market failures.",
            "free market",
            "market economy",
            "private ownership",
            tags=("economics", "civics"),
        ),
        entry(
            "recession",
            "Recessions",
            "A recession is a significant, broad decline in economic activity, often "
            "defined informally as two consecutive quarters of falling GDP. Income, "
            "employment and spending usually weaken together. Causes include financial "
            "shocks, demand collapses and tight monetary policy.",
            "economic downturn",
            "gdp decline",
            tags=("economics",),
        ),
        entry(
            "unemployment",
            "Unemployment",
            "Unemployment measures people who are actively looking for work but do not "
            "have a job. Economists distinguish frictional, structural and cyclical "
            "unemployment. Low unemployment can still hide underemployment and "
            "discouraged workers.",
            "jobless",
            "joblessness",
            "labour market",
            tags=("economics",),
        ),
        entry(
            "cryptocurrency",
            "Cryptocurrencies",
            "Cryptocurrencies are digital assets recorded on distributed ledgers such "
            "as blockchains, designed to work without a central bank. Bitcoin was the "
            "first widely used example. Prices are highly volatile, regulation varies, "
            "and holding a token does not by itself create cash flow.",
            "bitcoin",
            "crypto",
            "digital currency",
            tags=("economics", "technology"),
        ),
        # -- Technology ----------------------------------------------------
        entry(
            "robotics",
            "Robotics",
            "Robotics combines mechanical design, sensors, actuators and control "
            "software to build machines that can sense and act. Industrial robots "
            "dominate manufacturing, while mobile and humanoid robots remain harder to "
            "deploy in messy real-world settings. Autonomy ranges from remote control "
            "to learned policies.",
            "robots",
            "robot",
            "automation",
            tags=("technology", "computing"),
        ),
        entry(
            "cloud-computing",
            "Cloud computing",
            "Cloud computing provides computing resources over a network from remote "
            "data centres, usually paid for on demand. It spans infrastructure, "
            "platforms and software as a service, and enables elastic scaling. "
            "Trade-offs include dependence on connectivity, data location, cost "
            "control and vendor lock-in.",
            "cloud",
            "iaas",
            "paas",
            "saas",
            "aws",
            "azure",
            tags=("technology", "computing"),
        ),
        entry(
            "cybersecurity",
            "Cybersecurity",
            "Cybersecurity protects systems, networks and data from unauthorised access "
            "and disruption. Common defences include patching, strong authentication, "
            "least privilege, backups and user training. Phishing and stolen "
            "credentials remain among the most common initial attacks.",
            "security",
            "infosec",
            "phishing",
            "malware",
            tags=("technology", "computing"),
        ),
        entry(
            "semiconductor",
            "Semiconductors",
            "A semiconductor conducts electricity between a conductor and an insulator, "
            "and its behaviour can be controlled by doping and electric fields. Silicon "
            "is the dominant material. Transistors built from semiconductors are the "
            "basic switches of modern processors and memory.",
            "chips",
            "silicon",
            "transistor",
            "integrated circuit",
            tags=("technology", "computing"),
        ),
        entry(
            "renewable-energy",
            "Renewable energy",
            "Renewable energy comes from sources that are naturally replenished, such "
            "as sunlight, wind, flowing water, geothermal heat and biomass. It produces "
            "little direct carbon emissions but is often variable, so storage, grids "
            "and flexible demand matter. Costs have fallen sharply for solar and wind.",
            "solar power",
            "wind power",
            "clean energy",
            "geothermal",
            tags=("technology", "environment", "energy"),
        ),
        entry(
            "nuclear-power",
            "Nuclear power",
            "Nuclear power plants split heavy atomic nuclei such as uranium in a "
            "controlled chain reaction, using the heat to make steam and drive "
            "turbines. It produces low-carbon electricity but creates long-lived "
            "radioactive waste and has high upfront costs and accident risks. Fusion "
            "power remains experimental.",
            "nuclear energy",
            "fission",
            "uranium",
            "fusion",
            tags=("technology", "energy", "science"),
        ),
        entry(
            "gps",
            "GPS",
            "GPS is a satellite navigation system that uses precise timing signals from "
            "a constellation of satellites. A receiver compares arrival times to "
            "calculate its distance from several satellites and trilaterates its "
            "position; at least four signals are normally needed. It is one of several "
            "global navigation satellite systems.",
            "global positioning system",
            "navigation",
            "satnav",
            tags=("technology", "space"),
        ),
        # -- Mathematics ---------------------------------------------------
        entry(
            "statistics",
            "Statistics",
            "Statistics is the study of collecting, summarising and drawing conclusions "
            "from data under uncertainty. Descriptive statistics describe a sample; "
            "inferential statistics use probability to generalise to a population. "
            "Sampling method and study design matter as much as the maths.",
            "statistical",
            "data analysis",
            "inference",
            tags=("math", "statistics"),
        ),
        entry(
            "mean-median-mode",
            "Mean, median and mode",
            "The mean is the sum divided by the count, the median is the middle value "
            "when data are ordered, and the mode is the most frequent value. Outliers "
            "pull the mean more than the median, which is why income data often report "
            "medians. The best measure depends on the data and the question.",
            "average",
            "averages",
            "median",
            "mode",
            tags=("math", "statistics"),
        ),
        entry(
            "linear-algebra",
            "Linear algebra",
            "Linear algebra studies vectors, matrices and linear transformations. It "
            "provides tools for solving systems of equations, changing coordinates and "
            "finding eigenvalues. It underpins computer graphics, statistics, physics "
            "and machine learning.",
            "vectors",
            "eigenvalues",
            "linear transformation",
            tags=("math",),
        ),
        entry(
            "matrix",
            "Matrices",
            "A matrix is a rectangular array of numbers or symbols arranged in rows and "
            "columns. Matrices represent linear transformations and systems of "
            "equations; they can be added, multiplied, inverted and analysed with "
            "determinants and eigenvalues. Matrix multiplication is not generally "
            "commutative.",
            "matrices",
            "determinant",
            "inverse matrix",
            tags=("math",),
        ),
        entry(
            "game-theory",
            "Game theory",
            "Game theory studies strategic situations in which each player's outcome "
            "depends on the choices of others. A Nash equilibrium is a set of strategies "
            "where no player gains by changing alone. The prisoner's dilemma shows why "
            "individually rational choices can produce a worse collective result.",
            "nash equilibrium",
            "prisoner's dilemma",
            "zero-sum",
            tags=("math", "economics"),
        ),
        # -- Arts and culture ---------------------------------------------
        entry(
            "mozart",
            "Wolfgang Amadeus Mozart",
            "Wolfgang Amadeus Mozart (1756–1791) was an Austrian composer and child "
            "prodigy. He wrote more than 600 works, including symphonies, concertos, "
            "chamber music and operas such as The Marriage of Figaro and Don Giovanni. "
            "His music is admired for clarity, melody and dramatic timing.",
            "wolfgang amadeus mozart",
            "marriage of figaro",
            "don giovanni",
            tags=("arts", "music", "history"),
        ),
        entry(
            "van-gogh",
            "Vincent van Gogh",
            "Vincent van Gogh (1853–1890) was a Dutch Post-Impressionist painter known "
            "for bold colour, visible brushwork and subjects such as The Starry Night "
            "and Sunflowers. He produced a large body of work in roughly a decade and "
            "struggled with his mental health. He sold relatively few paintings while "
            "alive.",
            "vincent van gogh",
            "starry night",
            "sunflowers",
            "post-impressionism",
            tags=("arts", "painting"),
        ),
        entry(
            "michelangelo",
            "Michelangelo",
            "Michelangelo Buonarroti (1475–1564) was an Italian Renaissance sculptor, "
            "painter and architect. He carved David and the Pietà and painted the "
            "Sistine Chapel ceiling. He also designed the dome of St Peter's Basilica "
            "in Rome.",
            "michelangelo buonarroti",
            "sistine chapel",
            "david",
            "pieta",
            tags=("arts", "history"),
        ),
        entry(
            "poetry",
            "Poetry",
            "Poetry is a literary form that uses concentrated language, rhythm, imagery "
            "and sound to create meaning or feeling. Forms include sonnets, haiku, "
            "epics and free verse, and oral poetry predates writing. A poem's line "
            "breaks and sound patterns are part of how it works.",
            "poem",
            "poems",
            "sonnet",
            "haiku",
            "verse",
            tags=("arts", "literature"),
        ),
        entry(
            "film",
            "Film",
            "Film is a sequence of moving images, usually projected at 24 frames per "
            "second in cinemas, combined with sound and editing to tell a story or "
            "create an experience. The Lumière brothers held early public screenings in "
            "1895. Cinematography, editing and sound design are distinct crafts.",
            "cinema",
            "movies",
            "movie",
            "filmmaking",
            tags=("arts", "media"),
        ),
        entry(
            "architecture",
            "Architecture",
            "Architecture is the design of buildings and spaces, balancing structure, "
            "function, aesthetics, cost and environmental impact. Materials and "
            "construction methods shape what is possible, and buildings affect how "
            "people move and live. Sustainable design considers energy, water and "
            "lifetime carbon.",
            "buildings",
            "architect",
            "urban design",
            tags=("arts", "technology"),
        ),
        # -- Religion and philosophy --------------------------------------
        entry(
            "buddhism",
            "Buddhism",
            "Buddhism began in ancient India with Siddhartha Gautama, the Buddha, around "
            "the fifth century BCE. Its core teachings include the Four Noble Truths "
            "and the Eightfold Path, aimed at ending suffering. Major traditions "
            "include Theravada, Mahayana and Vajrayana.",
            "buddha",
            "buddhist",
            "four noble truths",
            "eightfold path",
            tags=("religion", "philosophy"),
        ),
        entry(
            "christianity",
            "Christianity",
            "Christianity is a monotheistic religion centred on the life and teachings "
            "of Jesus of Nazareth in first-century Judea. The Bible is its scripture, "
            "and most branches teach the Trinity. Major branches include Catholicism, "
            "Protestantism and Eastern Orthodoxy.",
            "christian",
            "jesus",
            "bible",
            "trinity",
            tags=("religion", "history"),
        ),
        entry(
            "islam",
            "Islam",
            "Islam is a monotheistic religion founded in seventh-century Arabia and "
            "centred on the Quran, which Muslims regard as the word of God revealed to "
            "the Prophet Muhammad. The Five Pillars include prayer, charity and "
            "fasting. Sunni and Shia are its largest branches.",
            "muslim",
            "quran",
            "muhammad",
            "five pillars",
            tags=("religion", "history"),
        ),
        entry(
            "hinduism",
            "Hinduism",
            "Hinduism is a family of traditions originating in South Asia, with diverse "
            "deities, practices and philosophical schools. Its texts include the Vedas, "
            "Upanishads and Bhagavad Gita, and key ideas include dharma, karma and "
            "moksha. It has no single founder or universally accepted authority.",
            "hindu",
            "vedas",
            "upanishads",
            "dharma",
            "karma",
            tags=("religion", "philosophy"),
        ),
        entry(
            "existentialism",
            "Existentialism",
            "Existentialism is a philosophical movement associated with thinkers such "
            "as Kierkegaard, Nietzsche and Sartre. It emphasises concrete human "
            "existence, freedom, choice and responsibility, often summed up as "
            "existence preceding essence. It is diverse rather than a single doctrine.",
            "sartre",
            "kierkegaard",
            "nietzsche",
            "existence precedes essence",
            tags=("philosophy",),
        ),
        # -- Health and everyday life -------------------------------------
        entry(
            "mental-health",
            "Mental health",
            "Mental health is the state of a person's emotional, psychological and "
            "social wellbeing. It exists on a spectrum and is shaped by biology, "
            "relationships, circumstances and stress. Effective treatments exist, and "
            "seeking professional help is not a sign of weakness.",
            "mental illness",
            "wellbeing",
            "psychological health",
            tags=("health", "everyday"),
        ),
        entry(
            "anxiety",
            "Anxiety",
            "Anxiety is a normal response to threat or uncertainty, but an anxiety "
            "disorder involves persistent fear or worry that interferes with daily "
            "life. Symptoms can include restlessness, a racing heart and avoidance. "
            "Therapy, exercise, sleep and medication can help; persistent symptoms "
            "deserve professional assessment.",
            "anxious",
            "anxiety disorder",
            "panic",
            tags=("health", "everyday"),
        ),
        entry(
            "meditation",
            "Meditation",
            "Meditation is a family of practices for training attention and awareness, "
            "often by focusing on the breath or observing thoughts without judgement. "
            "Mindfulness-based programs have evidence for reducing stress and "
            "rumination. It is not a replacement for medical or psychiatric care.",
            "mindfulness",
            "breathing exercise",
            tags=("health", "everyday"),
        ),
        entry(
            "hydration",
            "Hydration",
            "Hydration is the balance between water intake and water loss through "
            "urine, sweat, breathing and digestion. Needs vary with body size, climate, "
            "activity and diet. Pale-yellow urine and thirst are useful everyday cues; "
            "there is no universal eight-glasses rule.",
            "water intake",
            "dehydration",
            "drinking water",
            tags=("health", "everyday"),
        ),
        entry(
            "tea",
            "Tea",
            "Tea is made by steeping the leaves of Camellia sinensis in hot water. "
            "Green, oolong and black teas differ mainly in oxidation, and all contain "
            "caffeine and polyphenols. Herbal infusions such as peppermint or "
            "chamomile are not technically tea.",
            "green tea",
            "black tea",
            "oolong",
            "herbal tea",
            tags=("food", "everyday"),
        ),
        entry(
            "chocolate",
            "Chocolate",
            "Chocolate is made from fermented, roasted and ground cacao beans, combined "
            "with sugar, cocoa butter and sometimes milk. Dark chocolate has more cocoa "
            "solids and less sugar than milk chocolate. It contains small amounts of "
            "caffeine and is energy-dense, so portion size matters.",
            "cocoa",
            "cacao",
            "dark chocolate",
            tags=("food", "everyday"),
        ),
    )
