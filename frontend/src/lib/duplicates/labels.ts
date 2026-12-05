/**
 * Portal names for the duplicate pages. The pair and group endpoints carry the raw spider name
 * ("domoplius"), not the registry label the feed has, so the names are mirrored here. An
 * unknown source shows its raw name.
 */
const SOURCES: Record<string, string> = {
	aruodas: 'Aruodas.lt',
	realu: 'Realu.lt',
	domoplius: 'Domoplius.lt',
	alio: 'Alio.lt',
	skelbiu: 'Skelbiu.lt',
	rasknt: 'RaskNT.lt',
	capital: 'Capital.lt',
	meguvosbustas: 'Meguvos būstas',
	'pamario-nt': 'Pamario NT',
	ntseptynetas: 'NT Septynetas',
	alginosnt: 'Alginos NT',
	kretingosskelbimai: 'Kretingos skelbimai',
	vakarurenta: 'Vakarų renta',
	kampas: 'Kampas.lt',
	avitera: 'Avitera',
	ntkomanda: 'NT Komanda',
	ortusnt: 'Ortus NT',
	duprocentai: 'Du procentai',
	arasnt: 'Aras NT',
	eaukcionai: 'E. varžytynės',
	rinka: 'Rinka.lt',
	naminta: 'Naminta',
	remax: 'RE/MAX',
	savasbustas: 'Savas būstas',
	facebook: 'Facebook (NT Kretinga)'
};

export const sourceLabel = (source: string): string => SOURCES[source] ?? source;
