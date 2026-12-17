#pragma once

#include "Fabric.h"

namespace Canopy
{
// The room owns both projections. Frames are value snapshots, never browser content.
class Review final
{
public:
    Review(Fabric& Scene, Library* ReviewSpace);
    ~Review();

    Review(const Review&) = delete;
    Review& operator=(const Review&) = delete;

    void Receive(const J& Frame);
    void Update(double Seconds, V Eye);

private:
    struct FState;
    TUniquePtr<FState> State;
};
} // namespace Canopy
