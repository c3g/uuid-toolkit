export const API_BASE_URL = "";

function getErrorMessage(
  data,
  fallbackMessage
) {
  if (typeof data?.detail === "string") {
    return data.detail;
  }

  if (Array.isArray(data?.detail)) {
    const validationMessages = data.detail
      .map((item) => item?.msg)
      .filter(Boolean);

    if (validationMessages.length > 0) {
      return validationMessages.join(" ");
    }
  }

  if (typeof data?.message === "string") {
    return data.message;
  }

  return fallbackMessage;
}

export async function apiRequest(
  path,
  options = {}
) {
  const response = await fetch(
    `${API_BASE_URL}${path}`,
    options
  );

  const contentType =
    response.headers.get("content-type") || "";

  let data = null;

  if (
    contentType.includes(
      "application/json"
    )
  ) {
    data = await response.json();
  } else {
    const responseText =
      await response.text();

    if (responseText) {
      data = {
        message: responseText,
      };
    }
  }

  /*Checking for other errors and displaying error instead of crashing */
  if (!response.ok) {
    // oauth2-proxy answers an expired session with a bare 401; AuthContext
    // redirects to login on page load, later calls just say so.
    const message = response.status === 401
      ? "Your session has expired. Reload the page to sign in again."
      : getErrorMessage(
        data,
        `Request failed with status ${response.status}.`
      );

    const error = new Error(message);
    error.status = response.status;

    throw error;
  }

  return data;
}