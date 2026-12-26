#pragma once
#include "PrintPath.h"

namespace Canopy::Deposition
{
using Stroke = std::vector<Point>;

// A bounded number of representative layers keeps very dense imports
// readable in time-lapse. No downsampling is applied to the source object.
int LayerCount(const std::vector<Triangle>& Faces, double Height);
std::vector<Stroke> Contours(const std::vector<Triangle>& Faces, double Bottom, double Top, bool Flat);
} // namespace Canopy::Deposition
