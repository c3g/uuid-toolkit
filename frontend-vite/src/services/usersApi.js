import {
  apiRequest,
} from "./apiClient.js";

export function fetchUsers() {
  return apiRequest("/api/users");
}
