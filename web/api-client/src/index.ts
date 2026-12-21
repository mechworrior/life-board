import type { components, paths } from "./schema";

export * from "./answers";
export * from "./client";
export * from "./days";
export * from "./goals";
export * from "./offline";
export * from "./row-form";
export * from "./rows";
export * from "./settings-form";
export * from "./ui";
export type { components, paths };
export type Summary = components["schemas"]["Summary"];
export type AttentionItem = components["schemas"]["AttentionItem"];
export type PluginInfo = components["schemas"]["PluginInfo"];
export type Summaries = components["schemas"]["Summaries"];
export type SummaryOk = components["schemas"]["SummaryOk"];
export type SummaryError = components["schemas"]["SummaryError"];
export type SeriesStatus = components["schemas"]["SeriesStatus"];
export type CheckOwnedResponse = components["schemas"]["CheckOwnedResponse"];
export type LookupResult = components["schemas"]["LookupResult"];
export type LibraryChanges = components["schemas"]["LibraryChanges"];
export type LibraryCollectionList =
  components["schemas"]["LibraryCollectionList"];
export type LibraryCollectionOut =
  components["schemas"]["LibraryCollectionOut"];
export type CollectionStats = components["schemas"]["CollectionStats"];
export type StatsGroup = components["schemas"]["StatsGroup"];
export type LibraryItemList = components["schemas"]["LibraryItemList"];
export type LibraryItemIn = components["schemas"]["LibraryItemIn"];
export type LibraryItemOut = components["schemas"]["LibraryItemOut"];
export type PhotoOut = components["schemas"]["PhotoOut"];
export type GithubItemOut = components["schemas"]["GithubItemOut"];
export type GithubOverview = components["schemas"]["GithubOverview"];
export type Me = components["schemas"]["Me"];
export type CreationOptions =
  components["schemas"]["PublicKeyCredentialCreationOptionsJSON"];
export type RequestOptions =
  components["schemas"]["PublicKeyCredentialRequestOptionsJSON"];
export type RegistrationCredential =
  components["schemas"]["RegistrationResponseJSON"];
export type AuthenticationCredential =
  components["schemas"]["AuthenticationResponseJSON"];
export type FoodFavouriteIn = components["schemas"]["FoodFavouriteIn"];
export type FoodFavouriteOut = components["schemas"]["FoodFavouriteOut"];
export type FoodGoalOut = components["schemas"]["FoodGoalOut"];
export type FoodLog = components["schemas"]["FoodLog"];
export type FoodMealIn = components["schemas"]["FoodMealIn"];
export type FoodMealOut = components["schemas"]["FoodMealOut"];
export type FoodSettingsOut = components["schemas"]["FoodSettingsOut"];
export type FitnessGoalOut = components["schemas"]["FitnessGoalOut"];
export type FitnessLog = components["schemas"]["FitnessLog"];
export type FitnessWorkoutOut = components["schemas"]["FitnessWorkoutOut"];
export type FitnessSettingsOut = components["schemas"]["FitnessSettingsOut"];
