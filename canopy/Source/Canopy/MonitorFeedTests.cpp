#include "MonitorFeed.h"

#if WITH_EDITOR && WITH_DEV_AUTOMATION_TESTS
#include "Misc/AutomationTest.h"

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FCanopyDeskProjection, "Canopy.Workstations.ConfirmedSource",
                                 EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FCanopyDeskProjection::RunTest(const FString& Parameters)
{
    using namespace Canopy::MonitorFeed;
    const FString Agent(TEXT("abcd1234abcd1234abcd"));
    const auto Job = MakeShared<FJsonObject>();
    Job->SetStringField(TEXT("id"), Agent);
    Job->SetStringField(TEXT("receipt"), TEXT("1234567890abcdef1234"));
    auto Body = MakeShared<FJsonObject>();
    Job->SetObjectField(TEXT("excerpt"), Body);
    Body->SetStringField(TEXT("agent_id"), Agent);
    Body->SetStringField(TEXT("kind"), TEXT("diff"));
    Body->SetStringField(TEXT("name"), TEXT("Helix.cpp"));
    Body->SetNumberField(TEXT("at_ms"), 120);
    Body->SetArrayField(TEXT("lines"),
                        {MakeShared<FJsonValueString>(TEXT("-old()")), MakeShared<FJsonValueString>(TEXT("+fresh()")),
                         MakeShared<FJsonValueString>(TEXT("-second()")),
                         MakeShared<FJsonValueString>(TEXT("+last()"))});
    Body->SetStringField(TEXT("encoding"), TEXT("utf8"));
    Body->SetStringField(TEXT("eol"), TEXT("lf"));
    auto Read = [&Job, &Body](double First, double Last)
    {
        Body->SetArrayField(TEXT("positions"),
                            {MakeShared<FJsonValueNumber>(First), MakeShared<FJsonValueNumber>(101),
                             MakeShared<FJsonValueNumber>(500), MakeShared<FJsonValueNumber>(Last)});
        return FReceipt::Read(Job).Edit;
    };
    const auto Patch = Read(101, 501);
    TestTrue(TEXT("Anchors on both sides survive a context gap"),
             Patch.Positions == TArray<int32>{101, 101, 500, 501});
    TestTrue(TEXT("Unknown old row is never guessed"), Read(0, 501).Positions == TArray<int32>{0, 101, 500, 501});
    TestTrue(TEXT("No inferred encoding or newline in a diff"), Patch.Encoding.IsEmpty() && Patch.Eol.IsEmpty());
    TestTrue(TEXT("Missing disclosure flag defaults to excerpt"), Patch.bLimited);
    TestTrue(TEXT("Reject a decreasing new side"), Read(101, 87).Positions.IsEmpty());
    TestTrue(TEXT("Reject a decreasing old side"), Read(800, 900).Positions.IsEmpty());
    TestTrue(TEXT("Reject a non-integral anchor"), Read(12.5, 500).Positions.IsEmpty());
    TestTrue(TEXT("Reject a negative anchor"), Read(-1, 500).Positions.IsEmpty());
    TestTrue(TEXT("Reject an oversized anchor"), Read(1, 10000000).Positions.IsEmpty());
    Body->SetArrayField(TEXT("positions"), {MakeShared<FJsonValueNumber>(5)});
    TestTrue(TEXT("Reject an unaligned array"), FReceipt::Read(Job).Edit.Positions.IsEmpty());

    Body->SetStringField(TEXT("kind"), TEXT("code"));
    Body->SetBoolField(TEXT("snapshot"), true);
    Body->SetBoolField(TEXT("truncated"), false);
    Body->SetNumberField(TEXT("offset"), 110);
    Body->SetStringField(TEXT("encoding"), TEXT("utf8-bom"));
    Body->SetStringField(TEXT("eol"), TEXT("crlf"));
    const FEdit File = FReceipt::Read(Job).Edit;
    TestTrue(TEXT("Snapshot preserves format"), File.Encoding == TEXT("utf8-bom") && File.Eol == TEXT("crlf"));
    TestTrue(TEXT("Unchanged snapshot has no typing range"), File.bSnapshot && !File.ObservedChange());
    TestTrue(TEXT("Physical offset replaces diff coordinates"), File.Offset == 110 && File.Positions.IsEmpty());
    TestFalse(TEXT("Explicit unabridged flag is respected"), File.bLimited);
    Body->SetNumberField(TEXT("offset"), 110.25);
    Body->SetStringField(TEXT("encoding"), TEXT("unknown"));
    Body->SetStringField(TEXT("eol"), TEXT("mix"));
    const auto Unknown = FReceipt::Read(Job).Edit;
    TestTrue(TEXT("Unknown metadata stays hidden"),
             Unknown.Encoding.IsEmpty() && Unknown.Eol.IsEmpty() && !Unknown.Offset);
    Body->SetStringField(TEXT("agent_id"), TEXT("1234567890abcdef1234"));
    TestTrue(TEXT("A different author's data never reaches this monitor"), FReceipt::Read(Job).Edit.Lines.IsEmpty());
    return true;
}
#endif
