# boardsurvey
A KiCad plugin to help assess and plan HDI layouts.

boardsurvey generates a heatmap of signal density/copper utilization across the PCB to indicate high traffic zones and help with splitting signals across multi-layer designs.

## Inputs
- PCB (inferred from open files)
- Copper Layers to Analyze: You can use all copper layers or restrict the analysis to any subset of layers as desired
- Grid Size: Determines the x-y size of the analysis square. Defaults to 1.5mm. Remember, this square also cuts vertically across all layers selected for analysis
- Output Color Scale: Defaults to a red-green gradien. Red indicates high utilization of available area, green indicates lower.
- Normalized/Absolute: If normalized scale is selected, either end of the gradient is pegged to the highest and lowest value in the dataset. For absolute, Red always equates to 100% and green to 0%

## Outputs

Example to be generated

## Methodology
This tool sections the PCB into an analysis grid and calculates the utlized copper area across all selected layers. For instance, on a two layer board with a 100% coverage plane on one layer/nothing on the other, the tool would report 50% copper coverage for each grid square. 

A normalized 
