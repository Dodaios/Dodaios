#pragma once

#include "CoreMinimal.h"
#include "Math/RotationMatrix.h"
#include "Typist.h"
#include "ShopMotion.h"
#include "WalkCycle.h"

// Rigid mechanical articulation. Each sample solves the whole pose once. No
// skeletal ticks, world queries, animation assets, or per-frame name building.
namespace CanopyMotion
{
enum class EMode : uint8
{
    Stand,
    Desk,
    Walk,
    Tool,
    Inspect,
    Print,
    Match,
    Compare
};

struct FPose
{
    // Two 46.5 cm footfalls on level ground. The route sets the stair cadence.
    static constexpr float WalkSpeedCm = 97.65f;
    static constexpr int32 JointCount = 36;

    static int32 JointIndex(FName Joint)
    {
        static const FName Keys[] = {TEXT("pelvis"),   TEXT("chest"),        TEXT("neck"),    TEXT("head"),
                                     TEXT("hip_l"),    TEXT("knee_l"),       TEXT("ankle_l"), TEXT("shoulder_l"),
                                     TEXT("elbow_l"),  TEXT("wrist_l"),      TEXT("index_l"), TEXT("index_tip_l"),
                                     TEXT("middle_l"), TEXT("middle_tip_l"), TEXT("ring_l"),  TEXT("ring_tip_l"),
                                     TEXT("little_l"), TEXT("little_tip_l"), TEXT("thumb_l"), TEXT("thumb_tip_l"),
                                     TEXT("hip_r"),    TEXT("knee_r"),       TEXT("ankle_r"), TEXT("shoulder_r"),
                                     TEXT("elbow_r"),  TEXT("wrist_r"),      TEXT("index_r"), TEXT("index_tip_r"),
                                     TEXT("middle_r"), TEXT("middle_tip_r"), TEXT("ring_r"),  TEXT("ring_tip_r"),
                                     TEXT("little_r"), TEXT("little_tip_r"), TEXT("thumb_r"), TEXT("thumb_tip_r")};
        static_assert(UE_ARRAY_COUNT(Keys) == JointCount, "Incomplete robot joint table");
        for (int32 Id = 0; Id < JointCount; ++Id)
        {
            if (Joint == Keys[Id])
                return Id;
        }
        return INDEX_NONE;
    }

    FTransform Local(FName Joint, const FTransform& Rest) const { return Local(JointIndex(Joint), Rest); }

    // Cache JointIndex at import time for crowds. Offsets in Rest stay intact.
    FTransform Local(int32 Id, const FTransform& Rest) const
    {
        if (Id < 0 || Id >= JointCount || Blend <= 0.f)
            return Rest;
        FTransform Result(Rest);
        const FQuat& Q = Rotations[Id];
        const FQuat Mirrored(-Q.X, Q.Y, -Q.Z, Q.W);
        Result.SetRotation(Rest.GetRotation() *
                           (Blend >= 1.f ? Mirrored : FQuat::Slerp(FQuat::Identity, Mirrored, Blend)));
        if (Id == 0)
            Result.AddToTranslation(PelvisDelta * Blend);
        return Result;
    }

    explicit FPose(EMode Mode, double Seconds, float Seed = 0.f, float Weight = 1.f,
                   const TWalkPose<FVector>* Walk = nullptr, const FDeskPose& Desk = {}, const FShopPose& Shop = {})
        : Blend(FMath::Clamp(Weight, 0.f, 1.f))
    {
        const bool bSit = Mode == EMode::Desk;
        const bool bPair = Mode == EMode::Match || Mode == EMode::Compare;
        const bool bWork = bPair || Mode == EMode::Inspect || Mode == EMode::Print || Mode == EMode::Tool;
        const float Partner = Mode == EMode::Match ? 1.f : -1.f;
        const float ProofCycle = .531f * float(Seconds);
        const float Beat = bPair ? Partner * FMath::Sin(ProofCycle) : 0.f;
        const float Gesture = bPair ? FMath::SmoothStep(.16f, .81f, Beat) : 0.f;
        const float Settle = bPair ? FMath::SmoothStep(.815f, .94f, Beat) : 0.f;
        const float Swatch = bPair ? FMath::SmoothStep(-.151f, .151f, -Partner * FMath::Cos(ProofCycle)) : 0.f;
        const float Consult =
            bPair ? FMath::SmoothStep(.52f, .98f, FMath::Cos(ProofCycle - Partner * .216f)) * (1.f - Gesture) : 0.f;
        const bool bWalk = Mode == EMode::Walk;
        const double DeskTime = Seconds + .271 * Seed;
        const float Time = float(Seconds) + .271f * Seed;
        const float Phase = bWalk && Walk ? static_cast<float>(Walk->Phase) : Time * 1.05f;
        const float Angle = 2.f * UE_PI * Phase;
        const float Breathe = FMath::Sin(1.71f * Time);
        const float Scan = FMath::Sin(1.6f * Time + .25f * FMath::Sin(2.34f * Time));
        const float Glance = FMath::Sin(.87f * Time);

        float Lean = 0.f;
        float Yaw = 0.f;
        float Look = 0.f;
        float Pitch = 5.f;
        switch (Mode)
        {
        case EMode::Desk:
            // The operator faces -Y. TaskScreen is at (+659, -735), the
            // terminal at (-659, -735) mm. Share the turn with the shoulders.
            Lean = float(1.5 + (4.3 - 2.7 * Desk.Mouse) * Desk.Reach);
            Yaw = float(6. * Desk.Gaze);
            Look = float(37. * Desk.Gaze);
            Pitch = float(7. + 8. * Desk.Reach - 3. * std::abs(Desk.Gaze) + 2.6 * Desk.Nod);
            break;
        case EMode::Match:
        case EMode::Compare:
            Lean = 36.f + 2.25f * Gesture - 10.f * Consult;
            Yaw = Partner * (2.5f + 7.f * Consult);
            Look = Partner * (7.f + 37.f * Consult + 17.f * Gesture);
            Pitch = 45.f + 2.5f * Gesture - 33.f * Consult;
            break;
        case EMode::Print:
            Lean = 27.f;
            Pitch = 43.f;
            break;
        case EMode::Inspect:
            Lean = 20.f;
            Yaw = -6.5f;
            Look = -6.f;
            Pitch = 37.f;
            break;
        case EMode::Tool:
            Lean = 22.f;
            Yaw = -2.f;
            Pitch = 39.f;
            break;
        case EMode::Walk:
            Lean = 3.f;
            Yaw = -3.f * FMath::Sin(Angle);
            Pitch = 4.f;
            break;
        case EMode::Stand:
            Pitch = 2.f;
            break;
        }
        if (bWork)
        {
            Lean += float(Shop.Lean);
            Yaw += float(Shop.Turn);
            // The head completes the turn begun by the torso. Subtract the
            // shoulders so the intake and handoff marks keep their bearings.
            Look = FMath::Lerp(Look, float(Shop.Azimuth) - Yaw, float(Shop.Attention));
            Pitch = FMath::Lerp(Pitch, float(Shop.Pitch), float(Shop.Attention)) + float(Shop.Nod);
        }
        const float Drift = bSit ? float(.29 + .39 * Desk.Reach) : 1.f;
        const float HeadDrift = bWork ? float(1. - .73 * Shop.Attention) : Drift;
        Lean += (bSit ? .35f : .54f) * Breathe;
        Yaw += .9f * Drift * Glance;
        Look += HeadDrift * ((bSit ? 2.7f : 5.2f) * Scan + 2.2f * FMath::Sin(.52f * Time));
        Pitch += HeadDrift * (1.5f * FMath::Sin(2.7f * Time) + Scan);

        // Work in the model's right-handed millimetre frame until Local().
        FVector Hip(0., 0., bSit ? 570. : 934.);
        if (bPair)
        {
            // Transfer weight over the planted feet to keep both elbows bent.
            Hip.Y = -66.f - 13.f * Gesture + 31.f * Consult;
            Hip.Z = 910.f - 5.f * Gesture + 14.f * Consult;
        }
        if (Mode == EMode::Print)
        {
            Hip.Y = -Shop.Forward();
            Hip.Z -= Shop.Lower();
        }
        if (bWalk)
            Hip = FVector(16.f * FMath::Sin(Angle), 0.,
                          Walk ? Walk->HipHeight : 906.f - 10.f * FMath::Cos(2.f * Angle));
        PelvisDelta = FVector(.1 * Hip.X, -.1 * Hip.Y, .1 * (Hip.Z - 940.));
        const FVector ChestPos = Hip + FVector(0., 0., 96.);
        const FQuat Chest = Rz(Yaw) * Rx(Lean) * Ry(bWalk ? 1.1f * FMath::Sin(Angle) : .39f * Drift * Scan);
        Rotations[0] = FQuat::Identity;
        Rotations[1] = Chest;
        Rotations[2] = Rz(.35f * Look) * Rx(.45f * (Pitch - Lean));
        Rotations[3] = Rz(.65f * Look) * Rx(.55f * (Pitch - Lean)) * Ry(1.45f * Drift * Glance);

        for (int32 Side = 0; Side < 2; ++Side)
        {
            const int32 Base = 4 + 16 * Side;
            const float S = Side == 0 ? 1.f : -1.f;
            FVector Ankle(102.f * S, 0., 95.);
            float Toe = 0.f;
            float Heading = 5.f * S;
            if (bSit)
                Ankle = FVector(128.f * S, -486.f + 33.f * S, 95.);
            if (bWalk && Walk)
            {
                Ankle = Walk->Feet[Side].Ankle;
                Heading = static_cast<float>(Walk->Feet[Side].Yaw);
                Toe = static_cast<float>(Walk->Feet[Side].Pitch);
            }
            else if (bWalk)
            {
                const float Step = Phase + .5f * Side;
                const float U = Step - FMath::FloorToFloat(Step);
                if (U < .5f)
                {
                    // Plant the sole. The actor advances by this distance in world space.
                    Ankle.Y = 930.f * (U - .25f);
                }
                else
                {
                    const float F = 2.f * U - 1.f;
                    const float Lift = FMath::Sin(UE_PI * F);
                    Ankle.Y = 232.5f - 465.f * F * F * (3.f - 2.f * F);
                    Ankle.Z += 70.f * Lift * Lift;
                    Toe = 9.f * FMath::Sin(2.f * UE_PI * F) * Lift;
                }
            }
            Solve(Base, Hip + FVector(94.f * S, 0., 0.), Ankle, FVector(.115f * S, -1., 0.), 435.f, 410.f, false,
                  FQuat::Identity, Rz(Heading) * Rx(Toe));

            const FVector Shoulder = ChestPos + Chest.RotateVector(FVector(218.f * S, 0., 389.));
            const float Pointing = bPair && Partner == S ? Gesture : 0.f;
            FVector WristPos;
            FVector Pole;
            FQuat Wrist;
            if (bSit)
            {
                const auto Hand = Desk.Wrist(Side, DeskTime);
                WristPos = FVector(Hand.X, Hand.Y, Hand.Z);
                Wrist = Rz(float(Hand.Yaw)) * Rx(-84.f);
                Pole = FVector(Hand.Pole, 1., -.81);
            }
            else if (bPair)
            {
                // The charts rotate by opposite four-degree turns. Columns 4/5 and 0/1
                // carry the same cyan and teal inks in the nearest row.
                const float Touch = Partner == S ? Settle : 0.f;
                const float Column = (Partner > 0.f ? -23.616f : -212.544f) + 47.232f * Swatch;
                const float TipX = (Partner > 0.f ? 335.f : -59.f) + .997564f * Column + Partner * 10.626f;
                const float TipY = -845.043f - Partner * .0697565f * Column;
                // The measured pad offset leaves 1.24 mm over the printed ink.
                const FVector Target(TipX + 12.426f * S, TipY + 119.960f, 1057.478f);
                const FVector Home(185.f * S + 3.f * Scan, -535.f + 52.f * Consult - 3.f * Breathe,
                                   959.3f + 41.f * Consult);
                WristPos = Home + (Target - Home) * Pointing;
                WristPos.Z += 38.f * (Pointing - Touch) + 128.f * Pointing * (1.f - Pointing);
                WristPos.Z += 80.f * Touch * Swatch * (1.f - Swatch);
                Wrist = Rz(S * (-4.f + 12.f * Pointing)) * Rx(-77.f + 16.f * Pointing);
                Pole = FVector(S * .86f, .94, -.88);
            }
            else if (bWork)
            {
                const bool bPage = Mode == EMode::Print;
                const auto Hand = Shop.Wrist(Side, DeskTime, bPage, Mode == EMode::Inspect);
                WristPos = FVector(Hand.X, Hand.Y, Hand.Z);
                Wrist = Rz(-S * (bPage ? 16.f : 19.f)) * Rx(bPage ? -82.f : -78.f) * Ry(bPage ? 0.f : 44.f * S);
                Pole = FVector(S * .74f, .83, -.81);
            }
            else
            {
                const float Swing = bWalk ? S * FMath::Cos(Angle) : 0.f;
                WristPos = FVector(S * (255.f + 5.f * Scan), -46.f + 173.f * Swing,
                                   Hip.Z + 19.f + 37.f * Swing * Swing + 4.f * Breathe);
                Wrist = Rx(-9.f + 22.f * Swing) * Rz(S * 78.f);
                Pole = FVector(S * .28f, 1., -.09);
            }
            Solve(Base + 3, Shoulder, WristPos, Pole, 289.f, 267.f, true, Chest, Wrist);

            for (int32 I = 0; I < 4; ++I)
            {
                float Curl;
                float Bend;
                if (bSit)
                {
                    const auto Finger = Desk.Finger(Side, I, DeskTime);
                    Curl = float(Finger.Curl);
                    Bend = float(Finger.Bend);
                }
                else if (bPair)
                {
                    static constexpr float RestCurl[] = {9.f, 10.f, 12.f, 15.f};
                    static constexpr float RestBend[] = {11.f, 11.f, 15.f, 17.f};
                    static constexpr float PointCurl[] = {6.5f, 63.f, 65.f, 66.f};
                    static constexpr float PointBend[] = {12.f, 88.f, 87.f, 85.f};
                    Curl = RestCurl[I] + Pointing * (PointCurl[I] - RestCurl[I]);
                    Bend = RestBend[I] + Pointing * (PointBend[I] - RestBend[I]);
                }
                else
                {
                    const bool bOpen = Mode == EMode::Print;
                    Curl = (bOpen ? 9.f : bWork ? 23.f : 11.f) + I * 2.7f + 1.4f * Scan;
                    Bend = (bOpen ? 10.f : bWork ? 33.f : 19.f) + I * 2.1f;
                }
                Rotations[Base + 6 + 2 * I] = Rx(Curl);
                Rotations[Base + 7 + 2 * I] = Rx(Bend);
            }
            // Both the proof table and the press leave the thumb lifted
            // off the paper. Keep the two-link arm trajectory unchanged.
            if (bSit)
            {
                double Spread, Root, Tip;
                const auto& Keys = Desk.Keys[Side];
                FTouch::ThumbAngles(Keys.Press[4], Keys.Weight, Spread, Root, Tip);
                Rotations[Base + 14] = Ry(float(S * Spread)) * Rx(float(Root));
                Rotations[Base + 15] = Ry(-21.f * S) * Rx(float(Tip));
                continue;
            }
            Rotations[Base + 14] = Ry(S * (bWork ? 32.f : 39.f)) * Rx(bPair || Mode == EMode::Print ? 16.f
                                                                      : bWork                       ? 24.f
                                                                                                    : 17.f);
            Rotations[Base + 15] = Ry(-21.f * S) * Rx(bPair ? 12.f : bWork ? 19.f : 8.f);
        }
    }

private:
    static constexpr float Deg = UE_PI / 180.f;
    float Blend;
    FVector PelvisDelta;
    FQuat Rotations[JointCount];

    static FQuat Rx(float A) { return FQuat(FVector(1., 0., 0.), A * Deg); }
    static FQuat Ry(float A) { return FQuat(FVector(0., 1., 0.), A * Deg); }
    static FQuat Rz(float A) { return FQuat(FVector(0., 0., 1.), A * Deg); }

    void Solve(int32 FirstIndex, const FVector& Origin, const FVector& End, const FVector& Pole, float First,
               float Second, bool bArm, const FQuat& Parent, const FQuat& Terminal)
    {
        const FVector Offset = End - Origin;
        const float D =
            FMath::Clamp(static_cast<float>(Offset.Size()), FMath::Abs(First - Second) + .04f, First + Second - .04f);
        const FVector Along = Offset.GetSafeNormal();
        const float T = .5f * (D + (First * First - Second * Second) / D);
        const float H = FMath::Sqrt(FMath::Max(0.f, First * First - T * T));
        const FVector Tendon = (Pole - Along * FVector::DotProduct(Pole, Along)).GetSafeNormal();
        const FVector U = Along * T + Tendon * H;
        const FVector V = Along * (D - T) - Tendon * H;
        const FVector Hinge = (bArm ? FVector::CrossProduct(V, U) : FVector::CrossProduct(U, V)).GetSafeNormal();
        const FQuat Upper = FRotationMatrix::MakeFromXZ(Hinge, -U).ToQuat();
        const FQuat Lower = FRotationMatrix::MakeFromXZ(Hinge, -V).ToQuat();
        Rotations[FirstIndex] = Parent.Inverse() * Upper;
        Rotations[FirstIndex + 1] = Upper.Inverse() * Lower;
        Rotations[FirstIndex + 2] = Lower.Inverse() * Terminal;
    }
};
} // namespace CanopyMotion
