#pragma once

#include "CoreMinimal.h"
#include "Dom/JsonObject.h"
#include "Typist.h"

// One read-only observer projection. Never retain JSON payloads in display state.
namespace Canopy::MonitorFeed
{
using FObject = TSharedPtr<FJsonObject>;

// Reject the entire field on escapes, C0/C1 controls, line separators or
// directional overrides. No terminal emulation, markup parsing or file access.
inline bool Printable(const FString& S, int32 Limit)
{
    if (S.Len() > Limit)
        return false;
    for (TCHAR Ch : S)
    {
        if (Ch < 32 || (Ch >= 127 && Ch <= 159) || (Ch >= 0x2028 && Ch <= 0x202e) || (Ch >= 0x2066 && Ch <= 0x2069) ||
            Ch == 0x200e || Ch == 0x200f || Ch == 0xfeff)
            return false;
    }
    return true;
}

inline FString Field(const FObject& Obj, const TCHAR* Key, int32 Limit = 72)
{
    FString Value;
    if (Obj && Obj->HasTypedField<EJson::String>(Key) && Obj->TryGetStringField(Key, Value) &&
        Printable(Value, Limit))
        return Value;
    return {};
}

inline int32 Count(const FObject& Obj, const TCHAR* Key)
{
    int32 Value = 0;
    return Obj && Obj->TryGetNumberField(Key, Value) ? FMath::Max(0, Value) : 0;
}

inline bool Flag(const FObject& Obj, const TCHAR* Key)
{
    bool Value = false;
    return Obj && Obj->TryGetBoolField(Key, Value) && Value;
}

constexpr const TCHAR* StateKeys[] = {
    TEXT("idle"),      TEXT("running"),  TEXT("waiting"), TEXT("done"),       TEXT("error"),    TEXT("stale"),
    TEXT("cancelled"), TEXT("thinking"), TEXT("writing"), TEXT("testing"),    TEXT("building"), TEXT("reading"),
    TEXT("searching"), TEXT("working"),  TEXT("shell"),   TEXT("delegating"), TEXT("unknown")};

inline FString Status(const FString& Key)
{
    for (const TCHAR* State : StateKeys)
        if (Key == State)
            return Key;
    return TEXT("unknown");
}

inline FString Identity(const FObject& Obj, const TCHAR* Key)
{
    const FString Tag = Field(Obj, Key, 20);
    if (Tag.Len() != 20)
        return {};
    for (TCHAR C : Tag)
        if (!(('0' <= C && C <= '9') || ('a' <= C && C <= 'f')))
            return {};
    return Tag;
}

inline bool FileName(const FString& Value)
{
    if (Value.IsEmpty() || !Printable(Value, 128) || Value[0] == '.' || Value.EndsWith(TEXT(".")) ||
        Value[0] == ' ' || Value.EndsWith(TEXT(" ")))
        return false;
    for (TCHAR C : Value)
        if (!(FChar::IsAlnum(C) || C == '_' || C == '-' || C == '.' || C == '+' || C == ' ' || C == '(' || C == ')' ||
              C >= 0x80))
            return false;
    return true;
}

// The observer already uses fixed program labels. Repeat that vocabulary at
// the display boundary so a malformed frame can never print command arguments.
inline FString ShellLabel(const FString& Label)
{
    if (Label.IsEmpty())
        return {};
    static const TSet<FString> Allowed = []()
    {
        TSet<FString> Result;
        TArray<FString> Programs;
        FString(TEXT("python python3 py pytest ruff mypy coverage node npm npx pnpm yarn bun deno ")
                    TEXT("tsc vitest jest eslint dotnet cargo rustc go make cmake ninja ctest msbuild ")
                        TEXT("java javac mvn gradle git rg grep find cat ls dir type bash sh zsh cmd pwsh ")
                            TEXT("powershell Get-Content Get-ChildItem Select-String Get-Item Get-Location"))
            .ParseIntoArrayWS(Programs);
        for (const FString& Name : Programs)
            Result.Add(Name);
        for (const TCHAR* Prefix : {TEXT("python -m "), TEXT("python3 -m "), TEXT("py -m ")})
            for (const TCHAR* Module : {TEXT("pytest"), TEXT("unittest"), TEXT("ruff"), TEXT("ruff check"),
                                        TEXT("mypy"), TEXT("build"), TEXT("compileall")})
                Result.Add(FString(Prefix) + Module);
        for (const TCHAR* Name : {TEXT("npm"), TEXT("pnpm"), TEXT("yarn"), TEXT("bun"), TEXT("deno"), TEXT("dotnet"),
                                  TEXT("cargo"), TEXT("go"), TEXT("mvn"), TEXT("gradle"), TEXT("ruff")})
            for (const TCHAR* Command :
                 {TEXT("test"), TEXT("check"), TEXT("lint"), TEXT("typecheck"), TEXT("build"), TEXT("compile")})
            {
                Result.Add(FString(Name) + TEXT(" ") + Command);
                if (FCString::Strcmp(Name, TEXT("npm")) == 0 || FCString::Strcmp(Name, TEXT("pnpm")) == 0 ||
                    FCString::Strcmp(Name, TEXT("yarn")) == 0 || FCString::Strcmp(Name, TEXT("bun")) == 0 ||
                    FCString::Strcmp(Name, TEXT("deno")) == 0)
                    Result.Add(FString(Name) + TEXT(" run ") + Command);
            }
        Result.Add(TEXT("cmake --build"));
        return Result;
    }();
    return Allowed.Contains(Label) ? Label : FString(TEXT("Shell"));
}

struct FEdit
{
    FString Name, Revision, Operation;
    TArray<FString> Lines, Files;
    TArray<int32> Positions;
    FString Encoding, Eol;
    int32 Offset = 0;
    int32 ChangeStart = 0, ChangeEnd = 0;
    int64 Timestamp = 0;
    bool bDiff = false;
    bool bSnapshot = false;
    bool bLimited = false;

    bool ObservedChange() const { return bSnapshot && ChangeStart < ChangeEnd; }
    bool operator==(const FEdit&) const = default;
};

// Keep optional source coordinates separate from text. A shortened patch
// cannot be numbered sequentially across context lines or separate hunks.
inline void ReadCoordinates(const FObject& E, FEdit& Edit)
{
    if (Edit.bSnapshot)
    {
        const FString Encoding = Field(E, TEXT("encoding"), 8);
        if (Encoding == TEXT("utf8") || Encoding == TEXT("utf8-bom"))
            Edit.Encoding = Encoding;
        const FString Eol = Field(E, TEXT("eol"), 4);
        if (Eol == TEXT("lf") || Eol == TEXT("crlf"))
            Edit.Eol = Eol;
        return;
    }
    const TArray<TSharedPtr<FJsonValue>>* Rows = nullptr;
    if (!Edit.bDiff || !E->TryGetArrayField(TEXT("positions"), Rows) || !Rows || Rows->Num() != Edit.Lines.Num())
        return;
    TArray<int32> Positions;
    int32 Old = 0, Current = 0;
    for (int32 Index = 0; Index < Rows->Num(); ++Index)
    {
        const auto& Row = (*Rows)[Index];
        double Number = 0.;
        if (!Row || Row->Type != EJson::Number || !Row->TryGetNumber(Number) ||
            !(Number >= 0. && Number <= 9999999.) || Number != FMath::FloorToDouble(Number))
            return;
        int32& Last = Edit.Lines[Index].StartsWith(TEXT("-")) ? Old : Current;
        if (Number > 0.)
        {
            if (Number <= Last)
                return;
            Last = int32(Number);
        }
        Positions.Add(int32(Number));
    }
    Edit.Positions = MoveTemp(Positions);
}

struct FAction
{
    FString Phase, Result, Stamp;
    bool operator==(const FAction&) const = default;
};

struct FCommand
{
    FString Program, State, Stamp;
    TOptional<int64> Exit;
    bool operator==(const FCommand&) const = default;
};

inline TArray<FCommand> Terminal(const FObject& Job)
{
    TArray<FCommand> Result;
    const TArray<TSharedPtr<FJsonValue>>* Rows = nullptr;
    if (!Job || !Job->TryGetArrayField(TEXT("terminal"), Rows) || !Rows || Rows->Num() > 6)
        return Result;
    const int32 LocalOffset = FMath::RoundToInt32((FDateTime::Now() - FDateTime::UtcNow()).GetTotalMinutes());
    for (const auto& Entry : *Rows)
    {
        const TArray<TSharedPtr<FJsonValue>>* Fields = nullptr;
        if (!Entry || !Entry->TryGetArray(Fields) || !Fields || Fields->Num() != 4)
            continue;
        const auto& R = *Fields;
        if (!R[0] || !R[1] || !R[2] || !R[3] || R[0]->Type != EJson::String || R[1]->Type != EJson::String ||
            R[2]->Type != EJson::Number || (R[3]->Type != EJson::Number && R[3]->Type != EJson::Null))
            continue;
        const FString Label = ShellLabel(R[0]->AsString());
        const FString State = R[1]->AsString();
        const double Ms = R[2]->AsNumber();
        if (Label.IsEmpty() || Label == TEXT("Shell") || !FMath::IsFinite(Ms) || Ms < 1. || Ms > 253402214399000. ||
            Ms != FMath::FloorToDouble(Ms) ||
            (State != TEXT("running") && State != TEXT("done") && State != TEXT("error") &&
             State != TEXT("cancelled")))
            continue;
        TOptional<int64> Exit;
        if (R[3]->Type == EJson::Number)
        {
            const double Code = R[3]->AsNumber();
            if (!FMath::IsFinite(Code) || Code < -2147483648. || Code > 4294967295. ||
                Code != FMath::FloorToDouble(Code) || State == TEXT("running") ||
                (State == TEXT("done") && Code != 0.))
                continue;
            Exit = int64(Code);
        }
        const auto At = FDateTime::FromUnixTimestamp(int64(Ms) / 1000) + FTimespan::FromMinutes(LocalOffset);
        Result.Add(FCommand{Label, State, At.ToString(TEXT("%H:%M:%S")), Exit});
    }
    return Result;
}

struct FReceipt
{
    FString Id, Receipt, Runner, Label, Badge, Project, Shell, ShellState, Partner;
    FString StatusKey = TEXT("idle");
    FString Activity = TEXT("idle");
    int32 Files = 0;
    int32 Passed = 0;
    int32 Failed = 0;
    bool bLimited = false;
    FEdit Edit;
    TArray<FAction> Recent;
    TArray<FCommand> Commands;

    bool operator==(const FReceipt&) const = default;

    static FReceipt Read(const FObject& Job)
    {
        FReceipt Data;
        Data.Id = Identity(Job, TEXT("id"));
        Data.Receipt = Identity(Job, TEXT("receipt"));
        if (Data.Id.IsEmpty() || Data.Receipt.IsEmpty())
            return {};
        Data.Runner = Field(Job, TEXT("runner"), 48);
        Data.Label = Field(Job, TEXT("label"), 48);
        Data.Badge = Field(Job, TEXT("badge"), 12);
        Data.Project = Field(Job, TEXT("project"), 80);
        Data.Partner = Field(Job, TEXT("partner"), 48);
        Data.StatusKey = Status(Field(Job, TEXT("state")));
        Data.Activity = Status(Field(Job, TEXT("activity")));
        Data.Shell = ShellLabel(Field(Job, TEXT("shell"), 32));
        Data.Commands = Terminal(Job);
        Data.ShellState = Status(Field(Job, TEXT("shell_state")));
        Data.Files = Count(Job, TEXT("files"));
        Data.Passed = Count(Job, TEXT("checks_passed"));
        Data.Failed = Count(Job, TEXT("checks_failed"));
        Data.bLimited = Flag(Job, TEXT("limited"));

        // Confirmed tool events are useful even when there is no code
        // excerpt. The event names are vocabulary keys, never tool payloads.
        const TArray<TSharedPtr<FJsonValue>>* Events = nullptr;
        if (Job->TryGetArrayField(TEXT("recent"), Events) && Events && Events->Num() <= 4)
        {
            const int32 LocalOffset = FMath::RoundToInt32((FDateTime::Now() - FDateTime::UtcNow()).GetTotalMinutes());
            for (const auto& Entry : *Events)
            {
                const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
                if (!Entry || !Entry->TryGetArray(Row) || !Row || Row->Num() != 3)
                    continue;
                const auto& R = *Row;
                if (!R[0] || !R[1] || !R[2] || R[0]->Type != EJson::String || R[1]->Type != EJson::String ||
                    R[2]->Type != EJson::Number)
                    continue;
                const FString Phase = Status(R[0]->AsString());
                const FString Result = Status(R[1]->AsString());
                const double Ms = R[2]->AsNumber();
                if (!FMath::IsFinite(Ms) || Ms < 1. || Ms > 253402214399000. ||
                    (Result != TEXT("done") && Result != TEXT("error") && Result != TEXT("cancelled")) ||
                    (Phase != TEXT("writing") && Phase != TEXT("testing") && Phase != TEXT("building") &&
                     Phase != TEXT("reading") && Phase != TEXT("searching") && Phase != TEXT("delegating") &&
                     Phase != TEXT("shell") && Phase != TEXT("working")))
                    continue;
                const auto When =
                    FDateTime::FromUnixTimestamp(int64(Ms) / 1000) + FTimespan::FromMinutes(LocalOffset);
                Data.Recent.Add(FAction{Phase, Result, When.ToString(TEXT("%H:%M:%S"))});
            }
        }

        const FObject* Excerpt = nullptr;
        if (!Job->TryGetObjectField(TEXT("excerpt"), Excerpt) || !Excerpt || !*Excerpt)
            return Data;
        const FObject& E = *Excerpt;
        const FString Kind = Field(E, TEXT("kind"));
        const FString Name = Field(E, TEXT("name"), 128);
        const TArray<TSharedPtr<FJsonValue>>* Lines = nullptr;
        if (Identity(E, TEXT("agent_id")) != Data.Id || (Kind != TEXT("diff") && Kind != TEXT("code")) ||
            !FileName(Name) || !E->TryGetArrayField(TEXT("lines"), Lines) || !Lines || Lines->IsEmpty() ||
            Lines->Num() > (Flag(E, TEXT("snapshot")) && Kind == TEXT("code") ? 26 : 12) ||
            !E->HasTypedField<EJson::Number>(TEXT("at_ms")) ||
            !E->TryGetNumberField(TEXT("at_ms"), Data.Edit.Timestamp) || Data.Edit.Timestamp <= 0 ||
            Data.Edit.Timestamp > 253402214399000LL)
            return Data;
        Data.Edit.Revision = Identity(E, TEXT("revision"));
        if (E->HasField(TEXT("revision")) && Data.Edit.Revision.IsEmpty())
            return Data;
        int32 TextUnits = Lines->Num() > 12 ? Lines->Num() - 1 : 0;
        for (const auto& Entry : *Lines)
        {
            FString Line;
            if (!Entry || Entry->Type != EJson::String || !Entry->TryGetString(Line) || !Printable(Line, 120) ||
                (Kind == TEXT("diff") && !(Line.StartsWith(TEXT("+")) || Line.StartsWith(TEXT("-")))))
            {
                Data.Edit = {};
                return Data;
            }
            TextUnits += Line.Len();
            if (TextUnits > 1440)
            {
                Data.Edit = {};
                return Data;
            }
            Data.Edit.Lines.Add(MoveTemp(Line));
        }
        Data.Edit.Name = Name;
        Data.Edit.Files.Add(Name);
        const TArray<TSharedPtr<FJsonValue>>* Paths = nullptr;
        if (E->TryGetArrayField(TEXT("paths"), Paths) && Paths && Paths->Num() <= 8)
            for (const auto& Entry : *Paths)
            {
                FString File;
                if (Entry && Entry->Type == EJson::String && Entry->TryGetString(File) && FileName(File) &&
                    Data.Edit.Files.Num() < 8)
                    Data.Edit.Files.AddUnique(MoveTemp(File));
            }
        const FString Op = Field(E, TEXT("op"), 8);
        if (Op == TEXT("create") || Op == TEXT("edit") || Op == TEXT("write"))
            Data.Edit.Operation = Op;
        double Offset = 0.;
        if (E->HasTypedField<EJson::Number>(TEXT("offset")) && E->TryGetNumberField(TEXT("offset"), Offset) &&
            Offset > 0. && Offset <= 9999999. && Offset == FMath::FloorToDouble(Offset))
            Data.Edit.Offset = int32(Offset);
        Data.Edit.bDiff = Kind == TEXT("diff");
        Data.Edit.bSnapshot = !Data.Edit.bDiff && Flag(E, TEXT("snapshot"));
        ReadCoordinates(E, Data.Edit);
        if (Data.Edit.bSnapshot && !Data.Edit.bDiff && Flag(E, TEXT("observed_change")))
        {
            double First = 0., Past = 0.;
            if (E->HasTypedField<EJson::Number>(TEXT("change_start")) &&
                E->HasTypedField<EJson::Number>(TEXT("change_end")) &&
                E->TryGetNumberField(TEXT("change_start"), First) && E->TryGetNumberField(TEXT("change_end"), Past) &&
                First >= 0. && First < Past && Past <= Data.Edit.Lines.Num() &&
                First == FMath::FloorToDouble(First) && Past == FMath::FloorToDouble(Past))
            {
                Data.Edit.ChangeStart = int32(First);
                Data.Edit.ChangeEnd = int32(Past);
            }
        }
        Data.Edit.bLimited = !E->HasTypedField<EJson::Boolean>(TEXT("truncated")) || Flag(E, TEXT("truncated"));
        return Data;
    }
};

inline CanopyMotion::FText16 Units(const FString& Text)
{
    CanopyMotion::FText16 Out;
    Out.reserve(Text.Len());
    for (TCHAR C : Text)
        Out.push_back(char16_t(C));
    return Out;
}

inline FString Text(const CanopyMotion::FText16& Units)
{
    FString Out;
    Out.Reserve(int32(Units.size()));
    for (char16_t C : Units)
        Out.AppendChar(TCHAR(C));
    return Out;
}

// One editor page: [line, before, after, has before, has after] per block.
inline bool Sheet(const TSharedPtr<FJsonValue>& Value, CanopyMotion::FDeskItem& Item)
{
    const FObject* Page = nullptr;
    const TArray<TSharedPtr<FJsonValue>>* Blocks = nullptr;
    if (!Value || !Value->TryGetObject(Page) || !Page || !*Page)
        return false;
    const FString Name = Field(*Page, TEXT("name"), 128);
    if (!FileName(Name) || !(*Page)->TryGetArrayField(TEXT("blocks"), Blocks) || !Blocks || Blocks->IsEmpty() ||
        Blocks->Num() > 64)
        return false;
    int32 Size = 0;
    for (const auto& Entry : *Blocks)
    {
        const TArray<TSharedPtr<FJsonValue>>* Fields = nullptr;
        double Line = 0.;
        FString Before, After;
        bool Old = false, New = false;
        if (!Entry || !Entry->TryGetArray(Fields) || !Fields || Fields->Num() != 5 ||
            !(*Fields)[0]->TryGetNumber(Line) || !(*Fields)[1]->TryGetString(Before) ||
            !(*Fields)[2]->TryGetString(After) || !(*Fields)[3]->TryGetBool(Old) || !(*Fields)[4]->TryGetBool(New) ||
            !(Line >= -1. && Line <= 9999999.))
            return false;
        Size += Before.Len() + After.Len();
        if (Size > 8192 || !Printable(Before.Replace(TEXT("\n"), TEXT(" ")), 8192) ||
            !Printable(After.Replace(TEXT("\n"), TEXT(" ")), 8192))
            return false;
        if (Old && New && Before == After)
            Item.Hunks.push_back({int(Line), Units(Before)});
        else
        {
            auto Hunk = CanopyMotion::Replacement(int(Line), Units(Before), Units(After));
            Hunk.Drop = !New;
            Item.Hunks.push_back(MoveTemp(Hunk));
        }
    }
    const FString Op = Field(*Page, TEXT("op"), 8);
    Item.File = Units(Name);
    Item.Operation = TCHAR_TO_UTF8(*Op);
    Item.Partial = Flag(*Page, TEXT("partial"));
    return true;
}

// The steps of a watched desk, oldest first: written code, commands, searches
// and opened files. The observer has already masked private values.
inline std::vector<CanopyMotion::FDeskItem> Steps(const FObject& Job)
{
    using namespace CanopyMotion;
    std::vector<FDeskItem> Result;
    auto Bytes = [](const FString& Value) { return std::string(TCHAR_TO_UTF8(*Value)); };
    const TArray<TSharedPtr<FJsonValue>>* Rows = nullptr;
    if (!Job || !Job->TryGetArrayField(TEXT("work"), Rows) || !Rows || Rows->Num() > 8)
        return Result;
    for (const auto& Entry : *Rows)
    {
        const TArray<TSharedPtr<FJsonValue>>* Fields = nullptr;
        if (!Entry || !Entry->TryGetArray(Fields) || !Fields || Fields->Num() != 7)
            continue;
        const auto& R = *Fields;
        double Serial = 0., Stamp = 0., Code = 0.;
        FString Kind, State, Line;
        if (!R[0] || !R[0]->TryGetNumber(Serial) || !R[1] || !R[1]->TryGetString(Kind) || !R[2] ||
            !R[2]->TryGetString(State) || !R[3] || !R[3]->TryGetNumber(Stamp) || !R[4] || !R[5] ||
            !R[5]->TryGetString(Line) || !(Serial >= 1. && Serial < 9e15) ||
            !(Stamp >= 1. && Stamp < 253402214399000.) || Line.IsEmpty() || Line.Len() > 260 ||
            !Printable(Line.Replace(TEXT("\n"), TEXT(" ")), 260))
            continue;
        FDeskItem Item;
        const bool Paged = Sheet(R[6], Item);
        if (Kind == TEXT("code") && Paged)
            Item.Step = EDeskStep::Edit;
        else if (Kind == TEXT("command"))
            Item.Step = EDeskStep::Command;
        else if (Kind == TEXT("find"))
            Item.Step = EDeskStep::Find;
        else if (Kind == TEXT("open") && FileName(Line))
            Item.Step = EDeskStep::Open;
        else
            continue;
        // One call can both write a file and run it.
        Item.Id = (Item.Step == EDeskStep::Edit ? "e" : "s") + std::to_string(std::int64_t(Serial));
        Item.Stamp = std::int64_t(Stamp);
        Item.Text = Units(Line);
        Item.State = Bytes(Status(State));
        if (R[4]->Type == EJson::Number && R[4]->TryGetNumber(Code) && Code == FMath::FloorToDouble(Code) &&
            FMath::Abs(Code) < 4294967296.)
        {
            Item.HasExit = true;
            Item.Exit = std::int64_t(Code);
        }
        Result.push_back(MoveTemp(Item));
    }
    return Result;
}
} // namespace Canopy::MonitorFeed
